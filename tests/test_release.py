"""grove release (plan, prepare, the release PR): against bare repos and a gh stub, never GitHub."""
from __future__ import annotations

import json
import sys
import os
import subprocess
from pathlib import Path

import pytest

from conftest import CHECKOUT

sys.path.insert(0, str(CHECKOUT))
import grove_release as gr  # noqa: E402

PYPROJECT = '[project]\nname = "demo"\nversion = "0.1.0"\ndependencies = ["x==1.0.0"]\n\n[tool.other]\nversion = "9.9.9"\n'

GH = r'''
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "gh-calls.log", "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
if args[:2] == ["pr", "view"]:
    prs = json.loads((here / "prs.json").read_text())
    if (here / "gh-fail.txt").exists():
        print((here / "gh-fail.txt").read_text(), file=sys.stderr); sys.exit(1)
    if args[2] in prs:
        print(json.dumps(prs[args[2]])); sys.exit(0)
    print(f"GraphQL: Could not resolve to a PullRequest with the number of {args[2]}.", file=sys.stderr); sys.exit(1)
if args[:2] == ["pr", "list"]:
    f = here / "open-prs.json"
    print(f.read_text() if f.exists() else "[]"); sys.exit(0)
if args[:2] == ["pr", "edit"]:
    sys.exit(0)
if args[:2] == ["pr", "create"]:
    print("https://github.com/acme/demo/pull/99"); sys.exit(0)
if args[:2] == ["pr", "merge"]:
    prs = json.loads((here / "prs.json").read_text())
    if "--match-head-commit" in args and args[args.index("--match-head-commit") + 1] != prs[args[2]]["headRefOid"]:
        print("Pull request head branch was modified", file=sys.stderr); sys.exit(1)
    prs[args[2]]["state"] = "MERGED"
    prs[args[2]]["mergeCommit"] = {"oid": prs[args[2]]["willMerge"]}
    (here / "prs.json").write_text(json.dumps(prs)); sys.exit(0)
def answer(name, default):
    f = here / name
    return f.read_text() if f.exists() else default
if args[:1] == ["api"]:
    print(answer("protected.json", "true")); sys.exit(0)
if args[:2] == ["run", "list"]:
    print(answer("runs.json", '[{"databaseId": 5, "status": "completed", "conclusion": "success", "event": "push", "headBranch": "v0.1.1"}]')); sys.exit(0)
if args[:2] == ["run", "watch"]:
    sys.exit(0)
if args[:2] == ["release", "view"]:
    sys.exit(0 if (here / "releases.txt").exists() else 1)
if args[:2] == ["release", "create"]:
    (here / "releases.txt").write_text(args[2]); print("https://github.com/acme/demo/releases/tag/" + args[2]); sys.exit(0)
sys.exit(1)
'''


@pytest.fixture(autouse=True)
def no_real_bridge(sb):
    """grove release --merge asks the grove bridge's phone: never this machine's own. The "real default place" of the bridge's
    socket is a short folder of the test's (grove_release.real_default_sockets is replaced in the grove it runs, by a
    sitecustomize on PYTHONPATH: code, not an environment variable a caller could set), the environment gives that same
    place, and nothing is there until a test makes a fake bridge at it."""
    import shutil
    import tempfile
    for k in ("GROVE_SECRETS_SOCKET", "GM_SECRETS_SOCKET", "GM_SECRETS_DIR"):
        sb.env.pop(k, None)
    real = Path(tempfile.mkdtemp(prefix="grr", dir="/tmp" if sys.platform != "win32" else None))
    hook = real / "hook"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(
        f"import sys\nsys.path.insert(0, {str(sb.tool)!r})\nimport grove_release as gr\nfrom pathlib import Path\n"
        f"gr.real_default_sockets = lambda: [Path({str(real / 'grove-bridge' / 'secrets.sock')!r}), "
        f"Path({str(real / 'home' / '.config' / 'grove-bridge' / 'secrets' / 'secrets.sock')!r})]\n", encoding="utf-8")
    sb.env["PYTHONPATH"] = str(hook) + os.pathsep + sb.env.get("PYTHONPATH", "")
    sb.env["XDG_RUNTIME_DIR"] = str(real)
    sb.real_bridge_dir = real
    yield
    shutil.rmtree(real, ignore_errors=True)


# --- the pure parts -------------------------------------------------------------

def test_versions_are_plus_a_patch_unless_asked():
    assert gr.bump_version("1.4.2", "patch") == "1.4.3"
    assert gr.bump_version("1.4.2", "minor") == "1.5.0"
    assert gr.bump_version("1.4.2", "major") == "2.0.0"
    assert gr.bump_version("1.4.2", "2.5.0") == "2.5.0"
    assert gr.bump_version("1.4.2-edge.0", "patch") == "1.4.2" == gr.bump_version("1.4.2a0", "patch")  # a pre-release comes before its release
    assert gr.bump_version("1.4.2-edge.0", "minor") == "1.5.0" and gr.bump_version("1.4.2rc1", "major") == "2.0.0"
    with pytest.raises(gr.ReleaseError):
        gr.bump_version("1.0.0", "soon")


def test_version_files_are_detected_and_only_their_own_version_is_set(tmp_path):
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    (tmp_path / "package.json").write_text('{\n  "name": "d",\n  "version": "0.1.0",\n  "dependencies": {"a": "1.0.0"}\n}\n')
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "d"\nversion = "0.1.0"\n\n[dependencies]\nserde = { version = "1.0.0" }\n')
    (tmp_path / "build.gradle.kts").write_text('plugins {}\nversion = "0.1.0"\n')
    (tmp_path / "go.mod").write_text("module x\n")
    assert gr.detect_version_files(tmp_path) == ["pyproject.toml", "package.json", "Cargo.toml", "build.gradle.kts"]
    for name in gr.detect_version_files(tmp_path):
        assert gr.set_version(tmp_path / name, "0.1.1") == "0.1.0"
        assert gr.read_version(tmp_path / name) == "0.1.1"
    assert 'version = "9.9.9"' in (tmp_path / "pyproject.toml").read_text()
    assert "x==1.0.0" in (tmp_path / "pyproject.toml").read_text()
    assert '"a": "1.0.0"' in (tmp_path / "package.json").read_text()
    assert 'serde = { version = "1.0.0" }' in (tmp_path / "Cargo.toml").read_text()
    assert gr.set_version(tmp_path / "go.mod", "1.0.0") is None


def test_the_policy_is_checked_and_defaults_are_filled_in(tmp_path):
    assert gr.parse_policy_value("none") is None
    assert gr.parse_policy_value('{"from": "edge", "tag": "v{version}"}') == {"from": "edge", "tag": "v{version}"}
    for bad in ('{"nope": 1}', '{"tag": "release"}', '{"prepare": "uv lock"}', '{"downstream": [{"repo": "a"}]}', "[1]", "{not json"):
        with pytest.raises(ValueError):
            gr.parse_policy_value(bad)
    (tmp_path / "package.json").write_text('{"version": "1.0.0"}')
    p = gr.normalize(None, "trunk", tmp_path)
    assert (p["stable"], p["from"], p["tag"], p["versionFiles"], p["prepare"]) == ("trunk", "trunk", "v{version}", ["package.json"], [])
    p = gr.normalize({"stable": "main", "from": "edge", "versionFiles": ["VERSION.toml"], "tag": "rel-{version}"}, "trunk", tmp_path)
    assert (p["stable"], p["from"], p["versionFiles"]) == ("main", "edge", ["VERSION.toml"])
    assert gr.version_from_tag(p, "rel-1.2.3") == "1.2.3" and gr.version_from_tag(p, "v1.2.3") is None


def _sections(*specs):
    prs = [gr.shape_pr({"number": i, "title": t, "labels": [{"name": l} for l in ls], "body": ""}) for i, (t, ls) in enumerate(specs, 1)]
    return [gr.section_of(p) for p in prs]


def test_triage_labels_group_the_notes():
    assert _sections(("a", ["grove: feature"]), ("b", ["grove: bug"]), ("c", ["grove: docs"]), ("d", ["grove: other"])) == \
        ["Features", "Fixes", "Docs", "Other changes"]


def test_a_repos_own_labels_count_too():
    assert _sections(("a", ["enhancement"]), ("b", ["bug"]), ("c", ["documentation"])) == ["Features", "Fixes", "Docs"]


def test_a_label_wins_over_the_title():
    assert _sections(("Fix a thing", ["grove: feature"]), ("docs: x", ["bug"])) == ["Features", "Fixes"]


def test_without_a_label_the_title_decides():
    assert _sections(("Fix a thing", []), ("fix: a thing", []), ("docs: more", []), ("README tweak", []),
                     ("Fixture cleanup", []), ("Add a thing", []), ("Prefix handling", [])) == \
        ["Fixes", "Fixes", "Docs", "Docs", "Other changes", "Other changes", "Other changes"]


def test_notes_with_no_labels_at_all_keep_newest_first_under_other_changes():
    prs = [gr.shape_pr({"number": n, "title": f"T{n}", "labels": [], "body": ""}) for n in (9, 5)]
    notes = gr.release_notes(prs, "1.0.1", "v1.0.1")
    assert "### Other changes" in notes and "### Features" not in notes and notes.index("(#9)") < notes.index("(#5)")


def test_prs_are_found_in_merge_and_squash_subjects():
    subjects = ["Merge pull request #5 from o/x", "Fix a thing (#4)", "Merge pull request #5 again", "plain commit", "Add (#3)"]
    assert gr.pr_numbers(subjects) == [5, 4, 3]


def test_notes_group_by_label_and_call_out_userspace():
    prs = [gr.shape_pr({"number": 1, "title": "Add x", "labels": [{"name": "feature"}], "body": "Closes #9\nTest: ran it"}),
           gr.shape_pr({"number": 2, "title": "Fix y", "labels": [{"name": "bug"}], "body": ""}),
           gr.shape_pr({"number": 3, "title": "Rename z", "labels": [{"name": "breaking"}], "body": "tested: by hand"}),
           gr.shape_pr({"number": 4, "title": "Tidy", "labels": [], "body": ""})]
    assert prs[0]["issues"] == [9] and prs[0]["test"] == "ran it" and prs[2]["test"] == "by hand"
    notes = gr.release_notes(prs, "1.0.1", "v1.0.1")
    assert notes.index("### Breaking changes") < notes.index("### Features") < notes.index("### Fixes") < notes.index("### Other changes")
    assert "Heads up" in notes and "#3" in notes.split("### ")[0]
    assert "- Add x (#1), closes #9" in notes


def test_the_test_list_has_a_box_per_pr_and_held_ones_do_not_block():
    prs = [gr.shape_pr({"number": n, "title": f"T{n}", "labels": [], "body": "Test: yes" if n == 1 else ""}) for n in (1, 2)]
    body = gr.pr_body("notes\n", prs, {2})
    assert "- [ ] #1 T1: yes" in body and "- [ ] #2 T2: no test line in the PR (held out)" in body
    assert gr.unticked(body, {2}) == [1] and gr.unticked(body) == [1, 2]
    assert gr.unticked(body.replace("- [ ] #1", "- [x] #1"), {2}) == []


# --- the command ------------------------------------------------------------------

def world(sb, **release):
    base = sb.add_repo("demo", files={"pyproject.toml": PYPROJECT}, tracker=None, release=release or None)
    sb.git("tag", "v0.1.0", cwd=base)
    sb.git("push", "-q", "origin", "v0.1.0", cwd=base)
    sb.commit(base, {"a.txt": "1\n"}, "Add a (#3)")
    sb.commit(base, {"b.txt": "2\n"}, "Fix b (#4)")
    sb.git("push", "-q", "origin", "main", cwd=base)
    sb._stub("gh", GH)
    sb.set_pr(3, title="Add a", labels=[{"name": "feature"}], body="Closes #7\nTest: ran a")
    sb.set_pr(4, title="Fix b", labels=[{"name": "bug"}], body="")
    return base


def creates(sb):
    """Each gh pr create call, its --body-file's text standing in for a --body argument."""
    out = []
    for l in sb.calls("gh"):
        call = json.loads(l)
        if call[:2] == ["pr", "create"]:
            out.append(call + ["--body", Path(call[call.index("--body-file") + 1]).read_text(encoding="utf-8")])
    return out


def test_dry_run_plans_and_changes_nothing(sb):
    base = world(sb)
    r = sb.grove("release", "demo", "--dry-run")
    assert "v0.1.0 -> v0.1.1" in r.out and "#3 Add a" in r.out and "closes #7" in r.out and "#4 Fix b" in r.out
    assert "pyproject.toml" in r.out and "nothing changed" in r.out
    assert not (sb.dev / "demo" / "quick-Release0.1.1").exists() and not creates(sb)
    assert sb.git("branch", "-r", cwd=base).count("Release") == 0
    assert not (sb.home / ".grove" / "release").exists()


def test_a_pr_the_repo_does_not_have_is_skipped_and_noted(sb):
    base = world(sb)
    sb.commit(base, {"c.txt": "3\n"}, "Merge pull request #57 from other/copied")
    sb.git("push", "-q", "origin", "main", cwd=base)
    r = sb.grove("release", "demo", "--dry-run")
    assert "#3 Add a" in r.out and "#4 Fix b" in r.out
    assert "#57: no such PR in" in (r.out + r.err) and "copied history" in (r.out + r.err)


def test_any_other_gh_failure_stops_the_plan_naming_the_repo_and_pr(sb):
    world(sb)
    (sb.bin / "gh-fail.txt").write_text("HTTP 403: API rate limit exceeded", encoding="utf-8")
    r = sb.grove("release", "demo", "--dry-run", ok=None)
    assert r.code != 0
    out = r.out + r.err
    assert "gh pr view " in out and " failed for demo" in out and "rate limit" in out and "demo" in out


@pytest.mark.parametrize("msg", ["Could not resolve to a Repository with the name x/y", "HTTP 404: Not Found",
                                 "Could not resolve host: api.github.com"])
def test_a_repository_error_is_not_a_missing_pr(sb, msg):
    world(sb)
    (sb.bin / "gh-fail.txt").write_text(msg, encoding="utf-8")
    r = sb.grove("release", "demo", "--dry-run", ok=None)
    out = r.out + r.err
    assert r.code != 0 and "failed for demo" in out and msg in out and "no such PR" not in out


def test_pyproject_gets_the_pre_release_in_pep_440_and_other_files_as_configured(tmp_path):
    py, js = tmp_path / "pyproject.toml", tmp_path / "package.json"
    py.write_text(PYPROJECT, encoding="utf-8")
    js.write_text('{"name": "x", "version": "1.2.2"}\n', encoding="utf-8")
    for f in (py, js):
        gr.set_version(f, "1.2.3-edge.0")
    assert gr.read_version(py) == "1.2.3a0" and gr.read_version(js) == "1.2.3-edge.0"
    assert 'version = "9.9.9"' in py.read_text(encoding="utf-8")  # another table's version stays
    for f in (py, js):
        gr.set_version(f, "1.2.3")
    assert gr.read_version(py) == "1.2.3" == gr.read_version(js)
    assert gr.file_version("pyproject.toml", "1.2.3-rc.2") == "1.2.3rc2"
    assert gr.file_version("pyproject.toml", "1.2.3-custom.1") == "1.2.3-custom.1"


@pytest.mark.parametrize("quote", ['"', "'"])
def test_a_python_modules_version_line_is_read_and_written(tmp_path, quote):
    f = tmp_path / "__init__.py"
    f.write_text(f'"""Doc."""\n__version__ = {quote}1.2.2a0{quote}\n__all__ = ["__version__"]\n  __version__ = "9.9.9"\n', encoding="utf-8")
    assert gr.read_version(f) == "1.2.2a0"
    assert gr.set_version(f, "1.2.3-edge.0") == "1.2.2a0"
    assert gr.read_version(f) == "1.2.3a0"
    assert f'__version__ = {quote}1.2.3a0{quote}' in f.read_text(encoding="utf-8") and '  __version__ = "9.9.9"' in f.read_text(encoding="utf-8")
    gr.set_version(f, "1.2.3")
    assert gr.read_version(f) == "1.2.3"


@pytest.mark.parametrize("current", ["1.2.3a0", "1.2.3-edge.0"])
def test_a_release_from_a_pre_release_gives_the_plain_version(sb, current):
    base = world(sb)
    sb.git("tag", "-d", "v0.1.0", cwd=base)  # no release yet: the version comes from the file
    sb.git("push", "-q", "origin", ":refs/tags/v0.1.0", cwd=base)
    sb.commit(base, {"pyproject.toml": PYPROJECT.replace("0.1.0", current)}, "pre-release")
    sb.git("push", "-q", "origin", "main", cwd=base)
    assert "-> v1.2.3" in sb.grove("release", "demo", "--dry-run").out  # the pre-release's own release


def test_a_feature_label_still_gives_a_patch_and_minor_is_asked_for(sb):
    world(sb)
    assert "v0.1.0 -> v0.1.1" in sb.grove("release", "demo", "--dry-run").out
    assert "-> v0.2.0" in sb.grove("release", "demo", "minor", "--dry-run").out
    assert "-> v1.0.0" in sb.grove("release", "demo", "major", "--dry-run").out
    assert "-> v3.1.4" in sb.grove("release", "demo", "3.1.4", "--dry-run").out


def test_prepare_opens_the_release_pr_with_notes_and_a_test_list(sb):
    base = world(sb, prepare=[f'"{sys.executable}" -c "open(\'prepared.txt\', \'w\').write(\'ok\')"'])
    r = sb.grove("release", "demo")
    wt = sb.dev / "demo" / "quick-Release0.1.1"
    assert 'version = "0.1.1"' in (wt / "pyproject.toml").read_text() and 'version = "9.9.9"' in (wt / "pyproject.toml").read_text()
    assert (wt / "prepared.txt").read_text() == "ok"
    msg = sb.git("log", "-1", "--format=%B", cwd=wt)
    assert msg.strip() == "Release v0.1.1" and "Co-Authored" not in msg
    assert sb.git("rev-parse", "quick-Release0.1.1", cwd=sb.origin / "demo.git") == sb.git("rev-parse", "HEAD", cwd=wt)
    [call] = creates(sb)
    body = call[call.index("--body") + 1]
    assert call[call.index("--base") + 1] == "main" and call[call.index("--title") + 1] == "Release v0.1.1"
    assert "- Add a (#3), closes #7" in body and "- [ ] #3 Add a: ran a" in body and "- [ ] #4 Fix b" in body
    assert "Claude" not in body and "pull/99" in r.out
    assert sb.git("tag", "--list", "v0.1.1", cwd=base) == ""  # no tag: the merge is a later part


def test_running_again_resumes_and_does_not_open_a_second_pr(sb):
    world(sb)
    sb.grove("release", "demo")
    r = sb.grove("release", "demo")
    assert "Resuming" in r.out and "pull/99" in r.out and len(creates(sb)) == 1
    r = sb.grove("release", "demo", "--restart", "--dry-run")
    assert "v0.1.0 -> v0.1.1" in r.out


def test_a_failing_prepare_stops_and_resumes_where_it_was(sb):
    world(sb, prepare=[f'"{sys.executable}" -c "import sys; sys.exit(3)"'])
    r = sb.grove("release", "demo", ok=False)
    assert "failed (exit 3)" in r.err and not creates(sb)
    sb.repos[0]["release"]["prepare"] = []
    sb.save_repos()
    assert "pull/99" in sb.grove("release", "demo").out


def test_the_defaults_work_with_no_release_policy_and_a_held_pr_is_marked(sb):
    world(sb)
    sb.grove("release", "demo", "--hold", "4")
    [call] = creates(sb)
    assert "(held out)" in call[call.index("--body") + 1].split("- [ ] #4")[1]


def test_the_release_policy_is_set_and_dropped_with_policy(sb):
    sb.add_repo("mine", clone=False)
    from test_repos_local import make_local, read
    make_local(sb)
    sb.grove("policy", "mine", "--set", 'release={"from": "edge", "prepare": ["uv lock"]}')
    assert read(sb.tool / "repos.local.json")["repos"][0]["release"] == {"from": "edge", "prepare": ["uv lock"]}
    assert sb.grove("policy", "mine", "--set", 'release={"tag": "x"}', ok=False).code == 1
    sb.grove("policy", "mine", "--set", "release=none")
    assert "release" not in read(sb.tool / "repos.local.json")["repos"][0] or read(sb.tool / "repos.local.json")["repos"][0]["release"] is None


# --- review fixes -------------------------------------------------------------------

def test_a_dry_run_never_resumes_a_failed_release(sb):
    world(sb, prepare=[f'"{sys.executable}" -c "import sys; sys.exit(3)"'])
    sb.grove("release", "demo", ok=False)
    wt = sb.dev / "demo" / "quick-Release0.1.1"
    sb.repos[0]["release"]["prepare"] = [f'"{sys.executable}" -c "open(\'ran.txt\', \'w\').write(\'x\')"']
    sb.save_repos()
    (wt / "pyproject.toml").write_text(PYPROJECT)  # as the failed run left it, version not yet written
    r = sb.grove("release", "demo", "--dry-run")
    assert "in progress" in r.out and "nothing changed" in r.out and "v0.1.0 -> v0.1.1" in r.out
    assert not creates(sb) and not (wt / "ran.txt").exists() and 'version = "0.1.0"' in (wt / "pyproject.toml").read_text()


def test_a_nested_json_version_is_not_the_packages(tmp_path):
    p = tmp_path / "package.json"
    p.write_text('{\n  "config": {"version": "9.0.0", "x": ["a", {"version": "8"}]},\n  "name": "n \\"version\\": \\"7\\"",\n  "version": "1.2.3"\n}\n')
    assert gr.read_version(p) == "1.2.3"
    assert gr.set_version(p, "1.2.4") == "1.2.3"
    assert '"config": {"version": "9.0.0"' in p.read_text() and '"version": "1.2.4"\n}' in p.read_text()
    p.write_text('{"name": "n", "config": {"version": "9.0.0"}}')
    assert gr.read_version(p) is None and gr.detect_version_files(tmp_path) == []


def test_files_are_written_exactly_and_without_the_python_310_newline_argument(tmp_path, monkeypatch):
    from pathlib import Path as P
    real = P.write_text

    def old_python(self, data, encoding=None, errors=None, **kw):  # Python 3.9's signature
        assert "newline" not in kw, "Path.write_text(newline=) needs Python 3.10"
        return real(self, data, encoding=encoding, errors=errors)
    monkeypatch.setattr(P, "write_text", old_python)
    p = tmp_path / "pyproject.toml"
    p.write_bytes(b'[project]\r\nversion = "0.1.0"\r\n')
    assert gr.set_version(p, "0.1.1") == "0.1.0"
    assert p.read_bytes() == b'[project]\r\nversion = "0.1.1"\r\n'
    (tmp_path / "pin.txt").write_bytes(b"app: demo#v0.1.0\r\n")
    assert gr.replace_pin(tmp_path / "pin.txt", ["demo"], "v0.1.1") == 1
    assert (tmp_path / "pin.txt").read_bytes() == b"app: demo#v0.1.1\r\n"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need a privilege on Windows")
def test_a_manifest_link_out_of_the_worktree_is_refused(sb, tmp_path):
    base = world(sb, versionFiles=["pyproject.toml", "package.json"])
    outside = tmp_path / "elsewhere.json"
    outside.write_text('{"version": "5.0.0"}')
    (base / "package.json").symlink_to(outside)
    sb.git("add", "-A", cwd=base)
    sb.git("commit", "-q", "-m", "Add link (#5)", cwd=base)
    sb.git("push", "-q", "origin", "main", cwd=base)
    sb.set_pr(5, title="Add link")
    r = sb.grove("release", "demo", ok=False)
    assert "leaves the release worktree" in r.err and outside.read_text() == '{"version": "5.0.0"}' and not creates(sb)


def test_a_version_word_is_a_version_and_an_unknown_name_is_refused(sb):
    world(sb)
    inside = sb.dev / "demo" / "main"
    r = sb.grove("release", "minor", "--dry-run", cwd=inside)
    assert "-> v0.2.0" in r.out
    assert "-> v1.0.0" in sb.grove("release", "major", "--dry-run", cwd=inside).out
    assert "-> v0.1.9" in sb.grove("release", "0.1.9", "--dry-run", cwd=inside).out
    r = sb.grove("release", "dmeo", "--dry-run", cwd=inside, ok=False)
    assert "dmeo is not a repo" in r.err and "v0.1" not in r.out
    assert "Two versions" in sb.grove("release", "minor", "patch", "--dry-run", cwd=inside, ok=False).err


def test_an_edge_prerelease_tag_is_not_the_last_release(sb):
    base = world(sb)
    sb.commit(base, {"c.txt": "3\n"}, "Edge work (#6)")
    sb.git("tag", "v0.2.0-edge.7", cwd=base)
    sb.git("push", "-q", "origin", "main", "v0.2.0-edge.7", cwd=base)
    sb.set_pr(6, title="Edge work")
    r = sb.grove("release", "demo", "--dry-run")
    assert "v0.1.0 -> v0.1.1" in r.out and "#6 Edge work" in r.out and "#3 Add a" in r.out
    assert gr.version_from_tag({"tag": "v{version}"}, "v0.2.0-edge.7") is None
    assert gr.version_from_tag({"tag": "v{version}"}, "v0.2.0") == "0.2.0"


def test_the_source_branchs_manifests_are_read_not_the_base_clones(sb):
    base = world(sb, **{"from": "edge", "stable": "main"})
    sb.git("checkout", "-q", "-b", "edge", cwd=base)
    sb.commit(base, {"package.json": '{"name": "d", "version": "0.1.0"}\n'}, "Add manifest (#8)")
    sb.git("rm", "-q", "pyproject.toml", cwd=base)
    sb.git("commit", "-q", "-m", "Drop pyproject (#9)", cwd=base)
    sb.git("push", "-q", "origin", "edge", cwd=base)
    sb.git("checkout", "-q", "main", cwd=base)  # the base clone's own checkout still has pyproject.toml and no package.json
    sb.set_pr(8, title="Add manifest")
    sb.set_pr(9, title="Drop pyproject")
    r = sb.grove("release", "demo", "--dry-run")
    assert "version files: package.json" in r.out
    sb.grove("release", "demo")
    wt = sb.dev / "demo" / "quick-Release0.1.1"
    assert '"version": "0.1.1"' in (wt / "package.json").read_text() and not (wt / "pyproject.toml").exists()


def test_the_repos_own_checks_run_before_the_push(sb):
    world(sb, prepare=[])
    sb.repos[0]["preFinish"] = f'"{sys.executable}" -c "import sys; sys.exit(4)"'
    sb.save_repos()
    r = sb.grove("release", "demo", ok=False)
    assert "preFinish failed (exit 4)" in r.err and not creates(sb)
    assert "quick-Release0.1.1" not in sb.git("branch", "-a", cwd=sb.origin / "demo.git")
    r = sb.grove("release", "demo", "--skip-pre-finish")
    assert "preFinish check skipped" in creates(sb)[0][-1]


def test_required_signoffs_are_added_and_checked(sb):
    world(sb)
    sb.repos[0]["commitRules"] = {"signoff": "required"}
    sb.save_repos()
    sb.grove("release", "demo")
    wt = sb.dev / "demo" / "quick-Release0.1.1"
    assert "Signed-off-by: grove tests <tests@example.invalid>" in sb.git("log", "-1", "--format=%B", cwd=wt)


def test_an_existing_release_pr_is_used_not_created_again(sb):
    world(sb)
    (sb.bin / "open-prs.json").write_text(json.dumps([{"number": 41, "url": "https://github.com/acme/demo/pull/41"}]))
    r = sb.grove("release", "demo")
    assert not creates(sb) and "pull/41" in r.out
    assert json.loads((sb.home / ".grove" / "release" / "demo.json").read_text())["pr"] == 41
    assert any(json.loads(l)[:3] == ["pr", "edit", "41"] for l in sb.calls("gh"))


def test_restarting_onto_a_newer_source_refuses_the_old_worktree(sb):
    base = world(sb, prepare=[f'"{sys.executable}" -c "import sys; sys.exit(3)"'])
    sb.grove("release", "demo", ok=False)  # leaves quick-Release0.1.1 at the old source
    sb.commit(base, {"d.txt": "4\n"}, "Newer (#7)")
    sb.git("push", "-q", "origin", "main", cwd=base)
    sb.set_pr(7, title="Newer")
    r = sb.grove("release", "demo", "--restart", ok=False)
    assert "another state of main" in r.err and "#7" not in "".join(l for l in r.out.splitlines() if "version" in l)
    assert not creates(sb)


def test_a_fork_is_released_through_its_own_remote_and_slug(sb):
    base = world(sb)
    fork = sb.origin / "fork.git"
    sb.git("clone", "-q", "--bare", str(sb.origin / "demo.git"), str(fork), cwd=sb.root)
    sb.git("remote", "add", "fork", "https://github.com/acme/demo-fork.git", cwd=base)
    sb.git("config", f"url.{fork}.insteadOf", "https://github.com/acme/demo-fork.git", cwd=base)
    sb.git("config", "remote.fork.gh-resolved", "base", cwd=base)
    sb.commit(base, {"e.txt": "5\n"}, "Only on the fork (#8)")
    sb.git("push", "-q", "fork", "main", cwd=base)
    sb.git("reset", "-q", "--hard", "origin/main", cwd=base)
    sb.set_pr(8, title="Only on the fork")
    sb.grove("release", "demo")
    assert "quick-Release0.1.1" in sb.git("branch", cwd=fork) and "quick-Release0.1.1" not in sb.git("branch", cwd=sb.origin / "demo.git")
    calls = [json.loads(l) for l in sb.calls("gh")]
    assert all(c[c.index("-R") + 1] == "acme/demo-fork" for c in calls if c[:2] in (["pr", "view"], ["pr", "create"], ["pr", "list"]))
    assert any(c[:3] == ["pr", "view", "8"] for c in calls)


def test_downstream_prepare_must_be_a_list_of_strings():
    for bad in ("bun install", None, 5, [1]):
        with pytest.raises(ValueError):
            gr.parse_policy_value(json.dumps({"downstream": [{"repo": "a", "pin": "p", "prepare": bad}]}))
    assert gr.parse_policy_value(json.dumps({"downstream": [{"repo": "a", "pin": "p"}]}))


def test_the_plan_shows_each_prs_test_line(sb):
    world(sb)
    r = sb.grove("release", "demo", "--dry-run")
    assert "test: ran a" in r.out and "test: none in the PR" in r.out


# --- merge, tag, publish ------------------------------------------------------------------

BOXES = "- [x] #3 Add a: ran a\n- [x] #4 Fix b\n"


def merge_world(sb, body=BOXES, review="", edge=False, **release):
    """The release PR opened and, as GitHub would have, ready to merge: its merge commit made in the base clone.
    edge: an integration branch `edge` too (at main), for a release policy that releases from it."""
    base = world(sb, **release)
    if edge:
        sb.git("push", "-q", "origin", "main:edge", cwd=base)
    sb.grove("release", "demo")
    sb.git("fetch", "-q", "origin", cwd=base)
    sb.git("merge", "-q", "--no-ff", "-m", "Merge pull request #99 from acme/quick-Release0.1.1", "origin/quick-Release0.1.1", cwd=base)
    sb.git("push", "-q", "origin", "main", cwd=base)
    sha = sb.git("rev-parse", "HEAD", cwd=base)
    head = sb.git("rev-parse", "origin/quick-Release0.1.1", cwd=base)
    sb.set_pr(99, body=body, willMerge=sha, reviewDecision=review, mergeable="MERGEABLE", mergeCommit=None,
              baseRefName="main", headRefOid=head)
    return base, sha


def tty_grove(sb, answer, *args):
    """grove with a real terminal on stdin and stdout, the answer typed ahead: (exit code, stderr)."""
    import pty
    master, slave = pty.openpty()
    try:
        os.write(master, answer.encode())
        r = subprocess.run([sys.executable, str(sb.tool / "grove.py"), *args], cwd=sb.root, env=sb.env, stdin=slave, stdout=slave,
                           stderr=subprocess.PIPE, text=True, errors="replace", timeout=180)
    finally:
        os.close(master)
        os.close(slave)
    return r.returncode, r.stderr


def merges(sb):
    return [json.loads(l) for l in sb.calls("gh") if json.loads(l)[:2] == ["pr", "merge"]]


needs_tty = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")


def test_nobody_but_a_person_at_a_terminal_says_yes(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert gr.person_says_yes("Merge?") is False
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _="": "y")
    assert gr.person_says_yes("Merge?") is True
    monkeypatch.setattr("builtins.input", lambda _="": "")
    assert gr.person_says_yes("Merge?") is False


def test_without_merge_nothing_new_happens(sb):
    merge_world(sb)
    r = sb.grove("release", "demo")
    assert "--merge" in r.out and not merges(sb)


def test_no_terminal_no_merge_even_for_an_unprotected_branch(sb):
    base, _ = merge_world(sb)
    (sb.bin / "protected.json").write_text("false")
    r = sb.grove("release", "demo", "--merge", input="y\n", ok=False)
    assert "needs a yes" in r.err and not merges(sb)
    assert sb.git("tag", "--list", "v0.1.1", cwd=base) == ""


@needs_tty
def test_a_no_at_the_prompt_merges_nothing(sb):
    merge_world(sb)
    code, err = tty_grove(sb, "n\n", "release", "demo", "--merge")
    assert code == 1 and "needs a yes" in err and "(protected)" in err and not merges(sb)


@needs_tty
def test_a_yes_merges_tags_the_merge_commit_and_makes_the_release(sb):
    base, sha = merge_world(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    [m] = merges(sb)
    assert "--admin" not in m and "--merge" in m
    assert m[m.index("--match-head-commit") + 1] == sb.git("rev-parse", "origin/quick-Release0.1.1", cwd=base)
    email = sb.git("config", "user.email", cwd=base)
    assert email and m[m.index("--author-email") + 1] == email
    assert sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git") == sha
    assert (sb.bin / "releases.txt").read_text() == "v0.1.1"
    # run again: everything happened, nothing is repeated
    r = sb.grove("release", "demo", "--merge")
    assert "done already" in r.out and len(merges(sb)) == 1


@needs_tty
def test_an_unticked_box_blocks_unless_held_out_or_allowed(sb):
    merge_world(sb, body="- [x] #3 Add a\n- [ ] #4 Fix b\n")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "#4" in err and "unticked" in err and not merges(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge", "--allow-untested")
    assert code == 0, err
    assert len(merges(sb)) == 1


@needs_tty
def test_a_held_out_pr_does_not_block(sb):
    world(sb)
    sb.grove("release", "demo", "--hold", "4")
    base = sb.dev / "demo" / "main"
    sb.git("fetch", "-q", "origin", cwd=base)
    sb.git("merge", "-q", "--no-ff", "-m", "Merge pull request #99", "origin/quick-Release0.1.1", cwd=base)
    sb.git("push", "-q", "origin", "main", cwd=base)
    sb.set_pr(99, body="- [x] #3 Add a\n- [ ] #4 Fix b (held out)\n", willMerge=sb.git("rev-parse", "HEAD", cwd=base), reviewDecision="",
              baseRefName="main", headRefOid=sb.git("rev-parse", "origin/quick-Release0.1.1", cwd=base))
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err


@needs_tty
def test_a_required_review_is_only_passed_with_admin(sb):
    merge_world(sb, review="REVIEW_REQUIRED")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "required review" in err and not merges(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge", "--admin")
    assert code == 0, err
    assert "--admin" in merges(sb)[0]


@needs_tty
def test_an_existing_tag_elsewhere_is_never_moved(sb):
    base, sha = merge_world(sb)
    sb.git("tag", "v0.1.1", "v0.1.0", cwd=base)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "already exists" in err
    assert sb.git("tag", "--list", "v0.1.1", cwd=sb.origin / "demo.git") == ""


@needs_tty
def test_resumes_after_the_merge_and_after_the_tag(sb):
    base, sha = merge_world(sb, workflow="release.yml")
    (sb.bin / "runs.json").write_text('[{"databaseId": 5, "status": "completed", "conclusion": "failure", "event": "push", "headBranch": "v0.1.1"}]')
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "release.yml finished failure" in err
    assert len(merges(sb)) == 1 and sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git") == sha
    (sb.bin / "runs.json").write_text('[{"databaseId": 6, "status": "completed", "conclusion": "success", "event": "push", "headBranch": "v0.1.1"}]')
    r = sb.grove("release", "demo", "--merge")  # no terminal needed: the merge is not asked again
    assert "succeeded" in r.out and len(merges(sb)) == 1
    assert not (sb.bin / "releases.txt").exists()  # the workflow makes the release, not grove


def test_the_workflow_key_is_checked():
    assert gr.validate({"workflow": 3}) == ["'workflow' is a string"]
    assert gr.validate({"workflow": "release.yml"}) == []


@needs_tty
def test_without_a_git_email_the_flag_is_left_out(sb):
    base, _ = merge_world(sb)
    sb.git("config", "user.email", "", cwd=base)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert "--author-email" not in merges(sb)[0]


# --- review findings: a phone's yes, the checked commit, the base branch, the remote tag ------------

class FakeBridge:
    """The grove bridge's secrets socket: answers each request with replies(request) lines; keeps what it was asked."""

    def __init__(self, path, replies):
        import socket
        import threading
        self.requests, self.replies = [], replies
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(4)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                req = json.loads(data)
                self.requests.append(req)
                for line in self.replies(req):
                    conn.sendall((json.dumps(line) + "\n").encode())


@pytest.fixture
def bridge(sb):
    import shutil
    import socket
    import tempfile
    if not hasattr(socket, "AF_UNIX") or sys.platform == "win32":
        pytest.skip("the bridge's local socket is a Unix socket")
    d = Path(tempfile.mkdtemp(prefix="gr", dir="/tmp"))
    sb.env["GROVE_SECRETS_SOCKET"] = str(d / "s.sock")
    made = []

    def make(replies):
        made.append(FakeBridge(d / "s.sock", replies))
        return made[0]
    yield make
    for b in made:
        b.srv.close()
    shutil.rmtree(d, ignore_errors=True)


def test_a_phones_yes_merges_without_any_terminal_and_names_what_it_approves(sb, bridge):
    base, sha = merge_world(sb)
    b = bridge(lambda q: [{"ok": True, "approved": True, "device": "pixel"}])
    r = sb.grove("release", "demo", "--merge")
    [q] = b.requests
    head = sb.git("rev-parse", "origin/quick-Release0.1.1", cwd=base)
    assert q["op"] == "approve" and "demo" in q["what"] and "#99" in q["what"] and "main" in q["what"] and head[:9] in q["what"]
    assert head in q["detail"] and "main" in q["detail"]
    assert "tag" in q["what"] and "publish" in q["what"] and "tags the merge commit v0.1.1 and publishes the release" in q["detail"]
    assert len(merges(sb)) == 1 and sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git") == sha
    assert "cannot tell a person from a script" not in r.err


@pytest.mark.parametrize("reply", [{"ok": False, "error": "Denied."}, {"ok": False, "error": "Nobody approved it in time."}])
@needs_tty
def test_a_phones_no_is_final_even_with_a_yes_typed_at_the_terminal(sb, bridge, reply):
    merge_world(sb)
    bridge(lambda q: [reply])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "not approved on the phone" in err and not merges(sb)


@needs_tty
def test_with_no_bridge_the_terminal_prompt_says_it_cannot_tell_a_person_from_a_script(sb):
    merge_world(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert "cannot tell a person from a script" in err


@needs_tty
def test_a_bridge_with_no_phone_paired_falls_back_to_the_prompt(sb, bridge):
    merge_world(sb)
    bridge(lambda q: [{"ok": False, "error": "No phone is paired to approve on this bridge."}])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert "cannot tell a person" in err


def test_a_push_while_the_phone_decides_is_not_merged_under_the_old_checks(sb, bridge):
    base, _ = merge_world(sb)

    def pushed_meanwhile(q):
        prs = json.loads((sb.bin / "prs.json").read_text())
        prs["99"]["headRefOid"] = "f" * 40
        (sb.bin / "prs.json").write_text(json.dumps(prs))
        return [{"ok": True, "approved": True, "device": "pixel"}]
    bridge(pushed_meanwhile)
    r = sb.grove("release", "demo", "--merge", ok=False)
    assert "head branch was modified" in r.err and "afresh" in r.err
    assert sb.git("tag", "--list", "v0.1.1", cwd=sb.origin / "demo.git") == ""
    [m] = merges(sb)
    assert m[m.index("--match-head-commit") + 1] != "f" * 40


def test_a_pr_retargeted_to_another_branch_is_refused_before_asking(sb, bridge):
    merge_world(sb)
    sb.set_pr(99, body=BOXES, baseRefName="edge", headRefOid="a" * 40, mergeable="MERGEABLE", willMerge="b" * 40)
    b = bridge(lambda q: [{"ok": True, "approved": True}])
    r = sb.grove("release", "demo", "--merge", ok=False)
    assert "goes into edge, not main" in r.err and not b.requests and not merges(sb)


def test_a_remote_tag_must_be_the_merge_commit():
    sha, other = "a" * 40, "b" * 40
    assert gr.remote_tag_commit("", "v1") is None
    assert gr.remote_tag_commit(f"{other}\trefs/tags/v1\n", "v1") == other
    assert gr.remote_tag_commit(f"{other}\trefs/tags/v1\n{sha}\trefs/tags/v1^{{}}\n", "v1") == sha  # annotated: the peeled commit
    assert gr.remote_tag_commit(f"{other}\trefs/tags/v10\n", "v1") is None


@needs_tty
def test_a_tag_already_on_the_remote_at_the_merge_commit_is_done_not_repeated(sb):
    base, sha = merge_world(sb)
    sb.git("tag", "v0.1.1", sha, cwd=base)
    sb.git("push", "-q", "origin", "v0.1.1", cwd=base)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err


# --- review: only the bridge's own "no phone paired" falls back; a merge made elsewhere is approved too ---------------

def merged_outside(sb):
    base, sha = merge_world(sb)
    sb.set_pr(99, state="MERGED", mergeCommit={"oid": sha}, willMerge=sha, body=BOXES, baseRefName="main",
              headRefOid=sb.git("rev-parse", "origin/quick-Release0.1.1", cwd=base))
    return base, sha


def not_merged_and_not_tagged(sb):
    return not merges(sb) and sb.git("tag", "--list", "v0.1.1", cwd=sb.origin / "demo.git") == ""


@needs_tty
def test_a_socket_that_is_named_but_missing_is_never_a_reason_to_fall_back(sb):
    merge_world(sb)
    sb.env["GROVE_SECRETS_SOCKET"] = str(sb.root / "nope.sock")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "not approved on the phone" in err and "cannot tell a person" not in err
    assert not merges(sb)


@needs_tty
def test_a_bridge_that_hangs_up_without_answering_refuses(sb, bridge):
    merge_world(sb)
    bridge(lambda q: [])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "not approved on the phone" in err and "cannot tell a person" not in err and not merges(sb)


@needs_tty
def test_a_socket_that_refuses_the_connection_refuses(sb):
    import socket
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("no Unix sockets")
    merge_world(sb)
    path = Path("/tmp") / f"gr-stale-{os.getpid()}.sock"
    path.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(path))
    s.close()  # the file is left behind with nobody listening: connection refused
    try:
        sb.env["GROVE_SECRETS_SOCKET"] = str(path)
        code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    finally:
        path.unlink(missing_ok=True)
    assert code == 1 and "not approved on the phone" in err and "cannot tell a person" not in err and not merges(sb)


@needs_tty
def test_an_unrelated_error_that_mentions_paired_refuses(sb, bridge):
    merge_world(sb)
    bridge(lambda q: [{"ok": False, "error": "The paired device list could not be read."}])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "not approved on the phone" in err and "cannot tell a person" not in err and not merges(sb)


@needs_tty
def test_only_the_bridges_own_not_paired_answer_falls_back_and_the_warning_says_why(sb, bridge):
    merge_world(sb)
    bridge(lambda q: [{"ok": False, "error": "No phone is paired to approve on this bridge."}])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert "no phone is paired" in err and "cannot tell a person from a script" in err


@needs_tty
def test_no_bridge_at_the_default_place_says_so_and_does_not_claim_a_phone_is_unpaired(sb):
    merge_world(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert "no grove bridge on this machine" in err and "no phone is paired" not in err


@needs_tty
def test_approval_phone_never_falls_back_with_no_bridge(sb):
    merge_world(sb, approval="phone")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "release.approval is phone" in err and not merges(sb)


@needs_tty
def test_approval_phone_never_falls_back_when_no_phone_is_paired(sb, bridge):
    merge_world(sb, approval="phone")
    bridge(lambda q: [{"ok": False, "error": "No phone is paired to approve on this bridge."}])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "release.approval is phone" in err and not merges(sb)


def test_approval_phone_with_a_phones_yes_merges_with_no_terminal(sb, bridge):
    merge_world(sb, approval="phone")
    bridge(lambda q: [{"ok": True, "approved": True, "device": "pixel"}])
    sb.grove("release", "demo", "--merge")
    assert len(merges(sb)) == 1


def test_approval_phone_requests_phone_only_and_suppresses_desktop_link(sb, bridge):
    url = "https://box.example.ts.net/secret/" + "0123abcd-0123-4abc-8def-0123456789ab"
    merge_world(sb, approval="phone")
    b = bridge(lambda q: [{"pending": True, "id": "x", "url": url}, {"ok": True, "approved": True, "device": "pixel"}])
    r = sb.grove("release", "demo", "--merge")
    [q] = b.requests
    assert q.get("phoneOnly") is True and "link" not in q
    assert url not in r.err and "desktop" not in r.err.lower()
    assert len(merges(sb)) == 1


def test_approval_auto_still_offers_desktop_link(sb, bridge):
    url = "https://box.example.ts.net/secret/" + "0123abcd-0123-4abc-8def-0123456789ab"
    merge_world(sb)
    b = bridge(lambda q: [{"pending": True, "id": "x", "url": url}, {"ok": True, "approved": True, "device": "desk"}])
    r = sb.grove("release", "demo", "--merge")
    [q] = b.requests
    assert q.get("link") is True and "phoneOnly" not in q
    assert url in r.err


def test_the_approval_key_is_checked():
    assert gr.validate({"approval": "phone"}) == [] and gr.validate({"approval": "auto"}) == []
    assert len(gr.validate({"approval": "terminal"})) == 1


def test_a_merge_made_elsewhere_is_approved_before_the_tag_and_the_release(sb, bridge):
    base, sha = merged_outside(sb)
    b = bridge(lambda q: [{"ok": True, "approved": True, "device": "pixel"}])
    sb.grove("release", "demo", "--merge")
    [q] = b.requests
    assert "v0.1.1" in q["what"] and sha[:9] in q["what"] and "outside grove" in q["detail"]
    assert not merges(sb) and sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git") == sha
    assert (sb.bin / "releases.txt").read_text() == "v0.1.1"


def test_a_merge_made_elsewhere_with_nobody_to_ask_tags_nothing(sb):
    merged_outside(sb)
    r = sb.grove("release", "demo", "--merge", ok=False)
    assert "needs a yes" in r.err and not (sb.bin / "releases.txt").exists()
    assert not_merged_and_not_tagged(sb)


def test_a_phones_no_to_a_merge_made_elsewhere_tags_nothing(sb, bridge):
    merged_outside(sb)
    bridge(lambda q: [{"ok": False, "error": "Denied."}])
    sb.grove("release", "demo", "--merge", ok=False)
    assert not_merged_and_not_tagged(sb)


def test_the_tag_workflow_run_is_the_one_waited_for_not_the_push_to_stable(sb, bridge):
    merge_world(sb, workflow="release.yml")
    bridge(lambda q: [{"ok": True, "approved": True}])
    (sb.bin / "runs.json").write_text(json.dumps([
        {"databaseId": 9, "status": "completed", "conclusion": "failure", "event": "push", "headBranch": "main"},
        {"databaseId": 8, "status": "completed", "conclusion": "success", "event": "workflow_dispatch", "headBranch": "v0.1.1"},
        {"databaseId": 7, "status": "in_progress", "conclusion": None, "event": "push", "headBranch": "v0.1.1"}]))
    r = sb.grove("release", "demo", "--merge")
    assert "run 7" in r.out
    watches = [json.loads(l) for l in sb.calls("gh") if json.loads(l)[:2] == ["run", "watch"]]
    assert watches and watches[0][2] == "7"
    lists = [json.loads(l) for l in sb.calls("gh") if json.loads(l)[:2] == ["run", "list"]]
    assert "--event" in lists[0] and lists[0][lists[0].index("--branch") + 1] == "v0.1.1"


def test_a_remote_tag_elsewhere_that_the_fetch_did_not_see_is_refused(sb, bridge):
    """The race, end to end: another release makes the tag on the remote after grove's fetch (a git that does not fetch
    tags stands for the fetch having come first), so only ls-remote sees it."""
    import shutil
    base, sha = merge_world(sb)
    bridge(lambda q: [{"ok": True, "approved": True}])
    real = shutil.which("git")
    git_stub = ("import os, sys\nargs = sys.argv[1:]\n"
                "if args[:1] == ['fetch']:\n    args = ['--no-tags' if a == '--tags' else a for a in args]\n"
                f"os.execv({real!r}, [{real!r}] + args)\n")
    sb._stub("git", git_stub)
    sb.git("tag", "v0.1.1", "v0.1.0", cwd=sb.origin / "demo.git")
    r = sb.grove("release", "demo", "--merge", ok=False)
    assert "is on origin at" in r.err and "not treating it as done" in r.err
    assert sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git") == sb.git("rev-parse", "v0.1.0^{commit}", cwd=sb.origin / "demo.git")
    assert sb.git("tag", "--list", "v0.1.1", cwd=base) == "" and not (sb.bin / "releases.txt").exists()


# --- the default place is worked out from the account, not from variables a caller can set -----------------------

def a_bridge_at_the_real_default_place(sb, bridge_cls=None):
    """A fake bridge, listening where the real one would, that approves."""
    d = sb.real_bridge_dir / "grove-bridge"
    d.mkdir(parents=True, exist_ok=True)
    return FakeBridge(d / "secrets.sock", lambda q: [{"ok": True, "approved": True, "device": "pixel"}])


@needs_tty
@pytest.mark.parametrize("moved", ["XDG_RUNTIME_DIR", "GM_SECRETS_DIR", "HOME"])
def test_pointing_a_variable_at_an_empty_folder_does_not_make_the_bridge_vanish(sb, tmp_path, moved):
    if sys.platform == "win32":
        pytest.skip("Unix sockets")
    merge_world(sb)
    b = a_bridge_at_the_real_default_place(sb)
    try:
        empty = tmp_path / "empty"
        empty.mkdir()
        if moved == "HOME":  # grove's own state (~/.grove) moves with it; the bridge's socket does not
            import shutil
            shutil.copytree(sb.home / ".grove", empty / ".grove")
        if moved != "XDG_RUNTIME_DIR":
            sb.env.pop("XDG_RUNTIME_DIR")  # it comes first, so the later ones only show with it out of the way
        sb.env[moved] = str(empty)
        code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
        assert code == 1 and "not approved on the phone" in err and "points the socket at" in err
        assert "cannot tell a person" not in err and "no grove bridge" not in err and not merges(sb)
        assert not b.requests
    finally:
        b.srv.close()


@needs_tty
def test_unsetting_the_runtime_dir_does_not_hide_a_bridge_that_exists_there(sb):
    if sys.platform == "win32":
        pytest.skip("Unix sockets")
    merge_world(sb)
    b = a_bridge_at_the_real_default_place(sb)
    try:
        sb.env.pop("XDG_RUNTIME_DIR")
        sb.env["HOME"] = str(sb.real_bridge_dir / "home")  # the real home default: nothing there, but the runtime one has a socket
        code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
        assert code == 1 and "cannot tell a person" not in err and "no grove bridge" not in err and not merges(sb)
    finally:
        b.srv.close()


def test_real_defaults_come_from_the_account(monkeypatch):
    if not hasattr(os, "getuid"):
        pytest.skip("no user ids")
    import pwd
    monkeypatch.setenv("HOME", "/nowhere")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/nowhere")
    real = [str(x) for x in gr.real_default_sockets()]
    assert f"/run/user/{os.getuid()}/grove-bridge/secrets.sock" in real
    assert str(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config/grove-bridge/secrets/secrets.sock") in real
    assert not any("/nowhere" in x for x in real)


@needs_tty
def test_a_non_standard_runtime_dir_with_no_bridge_refuses_and_says_what_to_do_then_works_unset(sb, tmp_path):
    import shutil
    if sys.platform == "win32":
        pytest.skip("Unix sockets")
    merge_world(sb)
    sb.env["XDG_RUNTIME_DIR"] = str(tmp_path)  # WSLg's /mnt/wslg/runtime-dir, say: not where the account says
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and not merges(sb)
    assert "run this command with XDG_RUNTIME_DIR unset" in err and "pair a phone" in err
    # and the advice works: unset, with the home where the account says it is, it falls back to the prompt
    home = sb.real_bridge_dir / "home"
    shutil.copytree(sb.home / ".grove", home / ".grove")
    sb.env["HOME"] = str(home)
    sb.env.pop("XDG_RUNTIME_DIR")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert "no grove bridge on this machine" in err


# --- afterwards: downstream pins, the next pre-release, the announcement --------------------------

APP_PIN = '{\n  "name": "app",\n  "dependencies": {"demo": "github:acme/demo#v0.1.0", "other": "1.0.0"}\n}\n'


def app_repo(sb):
    return sb.add_repo("app", files={"package.json": APP_PIN}, tracker=None)


def pr_creates(sb):
    return [c for c in (json.loads(l) for l in sb.calls("gh")) if c[:2] == ["pr", "create"]]


@needs_tty
def test_nothing_afterwards_runs_unless_the_policy_names_it(sb):
    merge_world(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert len(pr_creates(sb)) == 1 and len(merges(sb)) == 1  # the release PR only


@needs_tty
def test_a_downstream_gets_a_pin_pr_that_is_opened_and_never_merged(sb):
    marker = f'"{sys.executable}" -c "open(\'prepared.txt\', \'w\').write(\'ok\')"'
    merge_world(sb, downstream=[{"repo": "app", "pin": "package.json", "prepare": [marker]}])
    app_repo(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    wt = sb.dev / "app" / "quick-Pin-demo-0.1.1"
    text = (wt / "package.json").read_text()
    assert "github:acme/demo#v0.1.1" in text and '"other": "1.0.0"' in text and (wt / "prepared.txt").read_text() == "ok"
    assert "quick-Pin-demo-0.1.1" in sb.git("branch", cwd=sb.origin / "app.git")
    assert sb.git("log", "-1", "--format=%s", cwd=wt) == "Pin demo v0.1.1"
    assert "Co-Authored" not in sb.git("log", "-1", "--format=%B", cwd=wt)
    pins = [c for c in pr_creates(sb) if c[c.index("--head") + 1] == "quick-Pin-demo-0.1.1"]
    assert len(pins) == 1 and pins[0][pins[0].index("--base") + 1] == "main"
    assert len(merges(sb)) == 1  # the release PR; the pin PR is for a person
    r = sb.grove("release", "demo", "--merge")
    assert "done already" in r.out and len(pr_creates(sb)) == 2


@needs_tty
def test_a_downstream_whose_pin_cannot_be_moved_stops_and_resumes(sb):
    merge_world(sb, downstream=[{"repo": "app", "pin": "package.json"}])
    sb.add_repo("app", files={"package.json": '{"name": "app"}\n'}, tracker=None)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "package.json has 0 tagged references to demo" in err
    assert len(merges(sb)) == 1 and sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git")
    wt = sb.dev / "app" / "quick-Pin-demo-0.1.1"
    (wt / "package.json").write_text(APP_PIN)
    r = sb.grove("release", "demo", "--merge")
    assert "github:acme/demo#v0.1.1" in (wt / "package.json").read_text() and len(merges(sb)) == 1
    assert "done already" in r.out


@needs_tty
def test_the_integration_branch_moves_to_the_next_pre_release(sb):
    merge_world(sb, edge=True, preRelease="{version}-edge.0", **{"from": "edge"})
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    branch = "quick-Next0.1.2-edge.0"
    wt = sb.dev / "demo" / branch
    assert 'version = "0.1.2a0"' in (wt / "pyproject.toml").read_text() and 'version = "9.9.9"' in (wt / "pyproject.toml").read_text()
    assert branch in sb.git("branch", cwd=sb.origin / "demo.git")
    [nxt] = [c for c in pr_creates(sb) if c[c.index("--head") + 1] == branch]
    assert nxt[nxt.index("--base") + 1] == "edge"
    assert len(merges(sb)) == 1


@needs_tty
def test_advance_edge_pushes_the_merge_back_and_the_next_version_directly(sb):
    merge_world(sb, edge=True, preRelease="{version}-edge.0", advanceEdge=True, **{"from": "edge"})
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    org = sb.origin / "demo.git"
    # pushed straight to edge: main merged back in, the version moved on, no PR and no branch for it
    assert 'version = "0.1.2a0"' in sb.git("show", "edge:pyproject.toml", cwd=org)
    r = subprocess.run(["git", "merge-base", "--is-ancestor", "main", "edge"], cwd=org)
    assert r.returncode == 0
    assert not [c for c in pr_creates(sb) if c[c.index("--head") + 1] == "quick-Next0.1.2-edge.0"]
    assert len(merges(sb)) == 1


@needs_tty
def test_a_refused_push_to_the_integration_branch_falls_back_to_a_pr(sb):
    merge_world(sb, edge=True, preRelease="{version}-edge.0", advanceEdge=True, **{"from": "edge"})
    hook = sb.origin / "demo.git" / "hooks" / "update"
    hook.write_text("#!/bin/sh\n[ \"$1\" = refs/heads/edge ] && exit 1\nexit 0\n")
    hook.chmod(0o755)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    branch = "quick-Next0.1.2-edge.0"
    assert branch in sb.git("branch", cwd=sb.origin / "demo.git")
    [nxt] = [c for c in pr_creates(sb) if c[c.index("--head") + 1] == branch]
    assert nxt[nxt.index("--base") + 1] == "edge"


@needs_tty
def test_a_pre_release_without_an_integration_branch_is_skipped(sb):
    merge_world(sb, preRelease="{version}-edge.0")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert len(pr_creates(sb)) == 1 and not (sb.dev / "demo" / "quick-Next0.1.2-edge.0").exists()


@needs_tty
def test_an_announce_command_gets_the_release_in_its_environment(sb):
    out = sb.root / "announced.txt"
    cmd = f'"{sys.executable}" -c "import os; open({str(out)!r}, \'w\').write(os.environ[\'GROVE_RELEASE_TAG\'] + \' \' + os.environ[\'GROVE_RELEASE_REPO\'])"'
    merge_world(sb, announce=cmd)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert out.read_text() == "v0.1.1 demo"


@needs_tty
def test_a_failing_announce_command_is_repeated_on_the_next_run_only(sb):
    merge_world(sb, announce=f'"{sys.executable}" -c "import sys; sys.exit(5)"')
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "announce command failed (exit 5)" in err and len(merges(sb)) == 1
    sb.repos[0]["release"]["announce"] = None
    sb.save_repos()
    r = sb.grove("release", "demo", "--merge")
    assert "published: done already" in r.out and len(merges(sb)) == 1


@needs_tty
def test_a_missing_bridge_does_not_fail_an_announce_through_notify(sb):
    merge_world(sb, announce="notify")
    sb.env["GROVE_NOTIFY_SOCKET"] = str(sb.root / "nowhere.sock")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0 and "announcement was not sent" in err


@needs_tty
def test_announce_notify_goes_to_the_bridge(sb):
    import shutil
    import socket
    import tempfile
    import threading
    if not hasattr(socket, "AF_UNIX") or sys.platform == "win32":
        pytest.skip("the bridge's local socket is a Unix socket")
    merge_world(sb, announce="notify")
    d = Path(tempfile.mkdtemp(prefix="grn", dir="/tmp"))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(d / "n.sock"))
    srv.listen(2)
    got = []

    def serve():
        conn, _ = srv.accept()
        with conn:
            data = b""
            while b"\n" not in data:
                data += conn.recv(4096)
            got.append(json.loads(data))
            conn.sendall(b'{"ok": true, "devices": 1}\n')
    threading.Thread(target=serve, daemon=True).start()
    sb.env["GROVE_NOTIFY_SOCKET"] = str(d / "n.sock")
    try:
        code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    finally:
        srv.close()
        shutil.rmtree(d, ignore_errors=True)
    assert code == 0, err
    assert got and got[0]["title"] == "Released v0.1.1 of demo"


def test_a_pin_moves_only_the_named_dependency_and_exactly_one_reference(tmp_path):
    f = tmp_path / "package.json"
    f.write_text('{"d": {"demo": "github:acme/demo#v0.1.0", "other": "github:acme/other#v0.1.0", "demo-x": "github:acme/demo-x#v0.1.0"}}')
    assert gr.replace_pin(f, ["demo", "acme/demo"], "v0.1.1") == 1
    assert f.read_text() == '{"d": {"demo": "github:acme/demo#v0.1.1", "other": "github:acme/other#v0.1.0", "demo-x": "github:acme/demo-x#v0.1.0"}}'
    assert gr.replace_pin(f, ["demo"], "v0.1.1") == 0
    one_line = tmp_path / "pins.txt"
    one_line.write_text("demo#v0.1.0 other#v0.1.0\n")  # a first version on the line that is not demo's is not touched, nor is the line's other
    gr.replace_pin(one_line, ["demo"], "v0.1.1")
    assert one_line.read_text() == "demo#v0.1.1 other#v0.1.0\n"
    two = tmp_path / "two.txt"
    two.write_text("demo#v0.1.0\ndemo@v0.1.0\n")
    for text in ("demo#v0.1.0\ndemo@v0.1.0\n", "other#v0.1.0\n", "demo only\n"):
        two.write_text(text)
        with pytest.raises(gr.ReleaseError):
            gr.replace_pin(two, ["demo"], "v0.1.1")
        assert two.read_text() == text


@needs_tty
def test_every_pin_file_of_a_repo_is_moved_in_one_pr_and_done_only_after_all(sb):
    merge_world(sb, downstream=[{"repo": "app", "pin": "package.json"}, {"repo": "app", "pin": "deps.txt"}])
    sb.add_repo("app", files={"package.json": APP_PIN, "deps.txt": "no pin here\n"}, tracker=None)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "deps.txt" in err and "not exactly one" in err
    state = json.loads((sb.home / ".grove" / "release" / "demo.json").read_text())
    assert "app" not in (state.get("downstream") or {}) and len(pr_creates(sb)) == 1
    wt = sb.dev / "app" / "quick-Pin-demo-0.1.1"
    (wt / "deps.txt").write_text("demo @ git+https://github.com/acme/demo@v0.1.0#subdirectory=python\n")
    sb.grove("release", "demo", "--merge")
    assert "demo@v0.1.1#subdirectory=python" in (wt / "deps.txt").read_text() and "demo#v0.1.1" in (wt / "package.json").read_text()
    pins = [c for c in pr_creates(sb) if c[c.index("--head") + 1] == "quick-Pin-demo-0.1.1"]
    assert len(pins) == 1


@needs_tty
def test_the_next_pre_release_uses_the_plans_version_files(sb):
    merge_world(sb, edge=True, preRelease="{version}-edge.0", **{"from": "edge"})
    # the policy's detection changes after the plan (the base clone gains a manifest): the plan's list is what is set
    sb.grove("release", "demo", "--merge", ok=None, input="")  # no terminal: stops at the merge, plan saved
    state_path = sb.home / ".grove" / "release" / "demo.json"
    state = json.loads(state_path.read_text())
    assert state["plan"]["versionFiles"] == ["pyproject.toml"]
    base = sb.dev / "demo" / "main"
    sb.commit(base, {"package.json": '{"version": "0.1.0"}\n'}, "local manifest")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert not (sb.dev / "demo" / "quick-Next0.1.2-edge.0" / "package.json").exists()
    assert 'version = "0.1.2a0"' in (sb.dev / "demo" / "quick-Next0.1.2-edge.0" / "pyproject.toml").read_text()



@needs_tty
def test_a_skipped_pre_finish_is_recorded_in_the_afterwards_prs(sb):
    merge_world(sb, edge=True, preRelease="{version}-edge.0", downstream=[{"repo": "app", "pin": "package.json"}], **{"from": "edge"})
    app_repo(sb)
    for r in sb.repos:
        r["preFinish"] = f'"{sys.executable}" -c "import sys; sys.exit(4)"'
    sb.save_repos()
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge", "--skip-pre-finish")
    assert code == 0, err
    assert len(pr_creates(sb)) == 3
    for c in pr_creates(sb)[1:]:
        assert "preFinish check skipped" in Path(c[c.index("--body-file") + 1]).read_text()


# --- GH-107: release status and plugin steps ---------------------------------------

STEP_PLUGIN = """#!/bin/sh
[ "$1" = grove-plugin ] && [ "$2" = release ] || exit 64
echo "$3 $GROVE_RELEASE_REPO $GROVE_RELEASE_TAG $GROVE_RELEASE_VERSION $GROVE_PLUGIN" >> "$STEP_LOG"
[ -f "$STEP_FAIL" ] && [ "$3" = "$(cat "$STEP_FAIL")" ] && { echo "step refused" >&2; exit 4; }
exit 0
"""


def install_step_plugin(sb, steps=None):
    import stat
    exe = sb.bin / "grove-steps"
    exe.write_text(STEP_PLUGIN, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    pack = json.loads((sb.tool / "pack.json").read_text(encoding="utf-8"))
    pack["plugins"] = [{"id": "steps", "name": "Steps", "command": ["grove-steps"], "contract": 1,
                        "releaseSteps": steps or {"before-tag": "check", "after-publish": "tell"}}]
    (sb.tool / "pack.json").write_text(json.dumps(pack), encoding="utf-8")
    sb.env["STEP_LOG"] = str(sb.root / "steps.log")
    sb.env["STEP_FAIL"] = str(sb.root / "steps.fail")
    return sb.root / "steps.log", sb.root / "steps.fail"


def test_status_lists_unreleased_prs_and_changes_nothing(sb):
    world(sb)
    r = sb.grove("release", "demo", "--status")
    assert "last release v0.1.0, 2 unreleased" in r.out and "#3 Add a" in r.out and "#4 Fix b" in r.out
    assert "in progress" not in r.out
    assert not (sb.home / ".grove" / "release").exists() and not creates(sb)
    assert "demo: last release" in sb.grove("release", "--status").out


def test_status_shows_a_release_in_progress_with_its_next_step(sb):
    world(sb)
    sb.grove("release", "demo")
    r = sb.grove("release", "demo", "--status")
    assert "release v0.1.1 in progress" in r.out and "pull/99" in r.out and "next, merge the release PR" in r.out
    assert len(creates(sb)) == 1


def test_status_titles_merge_commits_and_squash_commits():
    log = "Merge pull request #5 from o/x\x1fThe real title\n\x1e\nFix a thing (#4)\x1f\x1e\nplain\x1f\x1e"
    assert gr.unreleased(log) == [{"number": 5, "title": "The real title"}, {"number": 4, "title": "Fix a thing"}]
    pol = {"plugins": [], "downstream": [], "preRelease": None, "announce": None, "from": "main", "stable": "main"}
    assert gr.next_step({"done": ["prepared"]}, pol).startswith("merge")
    assert gr.next_step({"done": ["prepared", "merged", "tagged", "published"]}, pol) is None
    assert gr.next_step({"done": ["prepared", "merged"]}, {**pol, "plugins": ["p"]}).startswith("plugin steps before")


def test_the_plugins_key_is_checked():
    assert gr.parse_policy_value('{"plugins": ["steps"]}') == {"plugins": ["steps"]}
    with pytest.raises(ValueError):
        gr.parse_policy_value('{"plugins": "steps"}')
    assert gr.normalize(None, "main")["plugins"] == []


@needs_tty
def test_plugin_steps_run_before_the_tag_and_after_publishing_only_when_named(sb):
    merge_world(sb, plugins=["steps"])
    log, _ = install_step_plugin(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert log.read_text().splitlines() == ["before-tag demo v0.1.1 0.1.1 steps", "after-publish demo v0.1.1 0.1.1 steps"]


@needs_tty
def test_a_plugin_that_the_policy_does_not_name_never_runs(sb):
    merge_world(sb)
    log, _ = install_step_plugin(sb)
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 0, err
    assert not log.exists()


@needs_tty
def test_a_failing_plugin_step_stops_before_the_tag_and_resumes(sb):
    base, _ = merge_world(sb, plugins=["steps"])
    log, fail = install_step_plugin(sb)
    fail.write_text("before-tag")
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "before-tag step failed (exit 4)" in err
    assert sb.git("tag", "--list", "v0.1.1", cwd=sb.origin / "demo.git") == "" and len(merges(sb)) == 1
    fail.unlink()
    r = sb.grove("release", "demo", "--merge")
    assert r.code == 0 and "merged: done already" in r.out and len(merges(sb)) == 1
    assert log.read_text().splitlines().count("before-tag demo v0.1.1 0.1.1 steps") == 2  # repeated, once
    assert sb.git("rev-parse", "v0.1.1^{commit}", cwd=sb.origin / "demo.git")


@needs_tty
def test_a_policy_naming_an_undeclared_plugin_stops(sb):
    merge_world(sb, plugins=["ghost"])
    code, err = tty_grove(sb, "y\n", "release", "demo", "--merge")
    assert code == 1 and "'ghost'" in err and sb.git("tag", "--list", "v0.1.1", cwd=sb.origin / "demo.git") == ""


def test_status_says_so_when_the_from_branch_cannot_be_read(sb):
    world(sb, **{"from": "edge"})  # no edge branch on the remote
    r = sb.grove("release", "demo", "--status")
    assert "could not be read" in r.out and "origin/edge is not there" in r.out and "0 unreleased" not in r.out
    import grove_release as rel
    assert "could not be read: boom" in rel.format_status({"repo": "x", "last_tag": None, "unreleased": [], "why": "boom", "in_progress": None})


# --- GH-136: per-repo release lock -----------------------------------------------

def ready_to_publish(sb, **release):
    """A release whose PR is merged and tagged, ready for `--merge` to enter publish without a TTY or bridge."""
    base, sha = merge_world(sb, **release)
    sb.git("tag", "-a", "v0.1.1", sha, "-m", "Release v0.1.1", cwd=base)
    sb.git("push", "-q", "origin", "refs/tags/v0.1.1", cwd=base)
    state_path = sb.home / ".grove" / "release" / "demo.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["merge_sha"] = sha
    state["done"] = ["prepared", "merged", "tagged"]
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return base, sha, state_path, state_path.with_suffix(".lock")


def test_concurrent_merge_is_refused_while_publishing_and_lock_releases_on_completion(sb):
    import time
    _, _, _, lock = ready_to_publish(sb)
    pause_gh = (
        "import os, pathlib, time\n"
        "if __import__('sys').argv[1:3] == ['release', 'create'] and os.environ.get('PAUSE_READY'):\n"
        "    ready, go = pathlib.Path(os.environ['PAUSE_READY']), pathlib.Path(os.environ['PAUSE_GO'])\n"
        "    ready.write_text('waiting', encoding='utf-8')\n"
        "    deadline = time.time() + 15\n"
        "    while not go.exists() and time.time() < deadline:\n"
        "        time.sleep(0.05)\n"
    )
    sb._stub("gh", pause_gh + GH)
    ready = sb.root / "publish.ready"
    go = sb.root / "publish.go"
    env1 = dict(sb.env, PAUSE_READY=str(ready), PAUSE_GO=str(go))
    p1 = subprocess.Popen(
        [sys.executable, str(sb.tool / "grove.py"), "release", "demo", "--merge"],
        cwd=sb.root, env=env1, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.time() + 30
        while not ready.exists():
            assert p1.poll() is None, f"first run exited early: {p1.communicate()}"
            assert time.time() < deadline, "first run never reached gh release create"
            time.sleep(0.05)
        # The holder is the first run's grove process. On Windows a venv's python.exe is a launcher that starts
        # the real interpreter as its child, so the lock's PID need not be p1.pid there.
        holder = lock.read_text(encoding="utf-8").strip()
        assert holder.isdigit() and holder != str(os.getpid())
        if os.name != "nt":
            assert holder == str(p1.pid)
        calls_before = len(sb.calls("gh"))
        r2 = sb.grove("release", "demo", "--merge", ok=False)
        assert r2.code == 1
        assert "already in progress" in r2.err and holder in r2.err
        assert lock.exists() and lock.read_text(encoding="utf-8").strip() == holder
        assert len(sb.calls("gh")) == calls_before
        go.write_text("go", encoding="utf-8")
        out1, err1 = p1.communicate(timeout=30)
        assert p1.returncode == 0, out1 + err1
    finally:
        go.write_text("go", encoding="utf-8")
        if p1.poll() is None:
            p1.kill()
            p1.wait(timeout=10)
    assert (sb.bin / "releases.txt").read_text(encoding="utf-8") == "v0.1.1"
    release_creates = [c for c in (json.loads(l) for l in sb.calls("gh")) if c[:2] == ["release", "create"]]
    assert len(release_creates) == 1
    assert not lock.exists()
    r3 = sb.grove("release", "demo", "--merge")
    assert "done already" in r3.out and not lock.exists()


def test_release_lock_is_released_after_failed_run(sb):
    _, _, _, lock = ready_to_publish(sb, announce=f'"{sys.executable}" -c "import sys; sys.exit(5)"')
    r = sb.grove("release", "demo", "--merge", ok=False)
    assert r.code == 1 and "announce command failed (exit 5)" in r.err
    assert not lock.exists()
    sb.repos[0]["release"]["announce"] = None
    sb.save_repos()
    r2 = sb.grove("release", "demo", "--merge")
    assert r2.code == 0 and "published: done already" in r2.out
    assert not lock.exists()


def test_stale_release_lock_is_recovered(sb):
    _, _, _, lock = ready_to_publish(sb)
    lock.write_text("999999999", encoding="utf-8")
    r = sb.grove("release", "demo", "--merge")
    assert r.code == 0 and (sb.bin / "releases.txt").read_text(encoding="utf-8") == "v0.1.1"
    assert not lock.exists()
    lock.write_text("not-a-pid", encoding="utf-8")
    r2 = sb.grove("release", "demo", "--merge")
    assert r2.code == 0 and not lock.exists()


def test_release_lock_is_per_repo_and_read_only_modes_do_not_block(sb):
    _, _, _, lock = ready_to_publish(sb)
    sb.add_repo("other", files={"pyproject.toml": PYPROJECT}, tracker=None)
    other_lock = sb.home / ".grove" / "release" / "other.lock"
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        lock.write_text(str(sleeper.pid), encoding="utf-8")
        r_merge = sb.grove("release", "demo", "--merge", ok=False)
        assert r_merge.code == 1 and "already in progress" in r_merge.err
        r_run = sb.grove("release", "demo", ok=False)
        assert r_run.code == 1 and "already in progress" in r_run.err
        r_status = sb.grove("release", "demo", "--status")
        assert r_status.code == 0
        r_dry = sb.grove("release", "demo", "--dry-run")
        assert r_dry.code == 0 and "nothing changed" in r_dry.out
        r_other = sb.grove("release", "other")
        assert r_other.code == 0 and not other_lock.exists()
    finally:
        sleeper.kill()
        sleeper.wait(timeout=10)


def test_release_lock_is_never_seen_empty_and_keeps_new_holders_lock(sb, monkeypatch):
    import grove as g
    state_path = sb.home / ".grove" / "release" / "demo.json"
    lock_path = state_path.with_suffix(".lock")
    real_link = g.os.link
    inner = []

    def link_(src, dst, *a, **k):
        res = real_link(src, dst, *a, **k)
        if Path(dst) == lock_path and not inner:
            inner.append(1)
            try:
                with pytest.raises(gr.ReleaseError, match="already in progress"):
                    with gr.release_lock(g, state_path, "demo"):
                        pass
            finally:
                inner.pop()
                inner.append(2)
        return res

    monkeypatch.setattr(g.os, "link", link_)
    with gr.release_lock(g, state_path, "demo"):
        assert lock_path.exists()
    assert inner == [2] and not lock_path.exists()

    with gr.release_lock(g, state_path, "demo"):
        replacement = lock_path.with_name("demo.lock.new")
        replacement.write_text("12345", encoding="utf-8")
        os.replace(replacement, lock_path)
    assert lock_path.exists() and lock_path.read_text(encoding="utf-8") == "12345"


def test_concurrent_stale_lock_recovery_never_lets_two_releases_acquire_the_lock(sb, monkeypatch):
    import threading
    import grove as g

    state_path = sb.home / ".grove" / "release" / "demo.json"
    lock_path = state_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(g, "PID_LOCK_GUARD_WAIT", 0.5)

    # Part A: paused between finding the stale lock and removing it, a second arrival is refused and touches nothing.
    lock_path.write_text("999999999", encoding="utf-8")
    real_unlink = Path.unlink
    paused_unlink = []

    def unlink_(self, *a, **k):
        if self == lock_path and not paused_unlink:
            paused_unlink.append(1)
            with pytest.raises(gr.ReleaseError, match="already in progress|taking it over"):
                with gr.release_lock(g, state_path, "demo"):
                    pass
            assert lock_path.read_text(encoding="utf-8") == "999999999"
        return real_unlink(self, *a, **k)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", unlink_)
        with gr.release_lock(g, state_path, "demo"):
            assert lock_path.read_text(encoding="utf-8").strip() == str(os.getpid())
    assert paused_unlink == [1] and sorted(p.name for p in lock_path.parent.iterdir()) == []

    # Part B: a second recoverer in another thread, arriving while the first is mid-recovery, never holds the
    # lock at the same time: it waits on the guard, then finds the first run's live lock and is refused.
    lock_path.write_text("999999999", encoding="utf-8")
    monkeypatch.setattr(g, "PID_LOCK_GUARD_WAIT", 5.0)
    b_done = threading.Event()
    b_result = []
    started = []

    def run_b():
        try:
            with gr.release_lock(g, state_path, "demo"):
                b_result.append("acquired")
        except gr.ReleaseError as e:
            b_result.append(str(e))
        b_done.set()

    def unlink_b(self, *a, **k):
        if self == lock_path and not started:
            started.append(threading.Thread(target=run_b, daemon=True))
            started[0].start()
            assert not b_done.wait(timeout=0.3)  # B is held at the guard while A is mid-recovery
        return real_unlink(self, *a, **k)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", unlink_b)
        with gr.release_lock(g, state_path, "demo"):
            assert b_done.wait(timeout=10)
            assert lock_path.read_text(encoding="utf-8").strip() == str(os.getpid())
    started[0].join(timeout=10)
    assert len(b_result) == 1 and "already in progress" in b_result[0]
    assert not lock_path.exists()


def test_stale_release_lock_recovers_without_psutil_including_windows(sb, monkeypatch):
    import ctypes
    import grove as g

    state_path = sb.home / ".grove" / "release" / "demo.json"
    lock_path = state_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    # Part A: current OS without psutil.
    with monkeypatch.context() as mp:
        mp.setattr(g, "psutil", None)
        lock_path.write_text("999999999", encoding="utf-8")
        with gr.release_lock(g, state_path, "demo"):
            assert lock_path.read_text(encoding="utf-8").strip() == str(os.getpid())
        assert not lock_path.exists()
        lock_path.write_text(str(os.getpid()), encoding="utf-8")
        with pytest.raises(gr.ReleaseError, match="already in progress"):
            with gr.release_lock(g, state_path, "demo"):
                pass
        lock_path.unlink(missing_ok=True)

    # Part B: Windows _win_pid_alive without psutil.
    last_err = [0]
    closed = []

    def open_process(access, inherit, pid):
        last_err[0] = 0
        if pid == 999999999:
            last_err[0] = 87  # ERROR_INVALID_PARAMETER
            return None
        if pid == 4242:
            return 101
        if pid == 5000:
            return 102
        if pid == 6000:
            last_err[0] = 5  # ERROR_ACCESS_DENIED
            return None
        last_err[0] = 87
        return None

    def get_exit_code_process(handle, code_ref):
        code_ref._obj.value = 259 if handle == 102 else 1
        return 1

    def close_handle(handle):
        closed.append(handle)
        return 1

    import types
    fake_k32 = types.SimpleNamespace(  # plain functions, so grove can set argtypes/restype on them as on ctypes'
        OpenProcess=open_process, GetExitCodeProcess=get_exit_code_process, CloseHandle=close_handle)

    with monkeypatch.context() as mp:
        mp.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: fake_k32, raising=False)
        mp.setattr(ctypes, "get_last_error", lambda: last_err[0], raising=False)
        mp.setattr(g, "psutil", None)
        mp.setattr(g.os, "name", "nt")
        assert g._pid_alive(999999999) is False
        assert g._pid_alive(4242) is False
        assert g._pid_alive(5000) is True
        assert g._pid_alive(6000) is True
        assert g._pid_alive(0x1_0000_0000) is False
        assert closed == [101, 102]

        for dead_pid in ("999999999", "4242"):
            lock_path.write_text(dead_pid, encoding="utf-8")
            with gr.release_lock(g, state_path, "demo"):
                assert lock_path.read_text(encoding="utf-8").strip() == str(os.getpid())
            assert not lock_path.exists()

        for live_pid in ("5000", "6000"):
            lock_path.write_text(live_pid, encoding="utf-8")
            with pytest.raises(gr.ReleaseError, match="already in progress"):
                with gr.release_lock(g, state_path, "demo"):
                    pass
            lock_path.unlink(missing_ok=True)


def test_advance_edge_is_a_boolean_and_off_by_default():
    assert gr.validate({"advanceEdge": "yes"}) == ["'advanceEdge' is true or false"]
    assert gr.validate({"advanceEdge": True}) == []
    assert gr.normalize(None, "main")["advanceEdge"] is False
