"""grove release (plan, prepare, the release PR): against bare repos and a gh stub, never GitHub."""
from __future__ import annotations

import json
import sys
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
    if args[2] in prs:
        print(json.dumps(prs[args[2]])); sys.exit(0)
    sys.exit(1)
if args[:2] == ["pr", "create"]:
    print("https://github.com/acme/demo/pull/99"); sys.exit(0)
sys.exit(1)
'''


# --- the pure parts -------------------------------------------------------------

def test_versions_are_plus_a_patch_unless_asked():
    assert gr.bump_version("1.4.2", "patch") == "1.4.3"
    assert gr.bump_version("1.4.2", "minor") == "1.5.0"
    assert gr.bump_version("1.4.2", "major") == "2.0.0"
    assert gr.bump_version("1.4.2", "2.5.0") == "2.5.0"
    assert gr.bump_version("1.4.2-edge.0", "patch") == "1.4.3"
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
