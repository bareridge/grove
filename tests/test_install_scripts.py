"""GH-171: install.sh / install.ps1, the one-command setup."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from conftest import CHECKOUT

POSIX = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"),
                           reason="the installer runs on POSIX with bash")
SH = CHECKOUT / "install.sh"
PS1 = CHECKOUT / "install.ps1"
TAGS = ["v1.2.1", "v1.2.2", "v1.3.0-edge.39", "v1.3.0-edge.40"]


def sh(args, tmp_path, **kw):
    return subprocess.run(["bash", str(SH), *args], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}, **kw)


def git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                   check=True, capture_output=True)


@pytest.fixture
def engine(tmp_path):
    """A repo tagged like the engine: releases and edge pre-releases, the newest tag an edge one."""
    repo = tmp_path / "engine"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "edge")
    for i, t in enumerate(TAGS):
        (repo / "grove.py").write_text(str(i))
        git(repo, "add", "grove.py")
        git(repo, "commit", "-q", "-m", t)
        git(repo, "tag", t)
    return repo


def pick(engine, tmp_path, engine_json=None):
    pj = tmp_path / "pack.json"
    pj.write_text(json.dumps({} if engine_json is None else {"engine": engine_json}))
    r = subprocess.run(["bash", "-c", f'GROVE_INSTALL_SOURCE_ONLY=1 . "{SH}"; pick_engine_ref "{engine}" "{pj}"'],
                       capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@POSIX
def test_install_sh_parses():
    assert subprocess.run(["bash", "-n", str(SH)]).returncode == 0


@POSIX
def test_install_sh_dry_run_changes_nothing(tmp_path):
    r = sh(["--dry-run", "--dev", str(tmp_path / "dev"), "acme/team-pack"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert "team-pack/main" in r.stdout and "grove setup install" in r.stdout
    assert "grove-mobile" in r.stdout
    assert not (tmp_path / "dev").exists()


@POSIX
def test_install_sh_rejects_a_bare_name(tmp_path):
    r = sh(["--dry-run", "justaname"], tmp_path)
    assert r.returncode != 0 and "owner/name" in r.stderr


@POSIX
def test_install_sh_works_piped_through_bash(tmp_path):
    """curl | bash: the script is stdin, so --help and --dry-run must not need a script file."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    h = subprocess.run(["bash", "-s", "--", "--help"], input=SH.read_text(), capture_output=True, text=True, env=env)
    assert h.returncode == 0, h.stderr
    assert "one-command setup" in h.stdout and "--dry-run" in h.stdout
    d = subprocess.run(["bash", "-s", "--", "--dry-run", "--dev", str(tmp_path / "dev"), "acme/team-pack"],
                       input=SH.read_text(), capture_output=True, text=True, env=env)
    assert d.returncode == 0, d.stderr
    assert "grove setup install" in d.stdout and not (tmp_path / "dev").exists()


@POSIX
def test_install_sh_does_nothing_if_cut_short():
    """The body is in main(), called on the last line: a truncated download defines functions and runs none."""
    cut = SH.read_text().rsplit("\n[ -n", 1)[0]
    r = subprocess.run(["bash", "-s"], input=cut, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == ""


@POSIX
def test_default_engine_is_the_newest_release_not_an_edge_tag(engine, tmp_path):
    assert pick(engine, tmp_path) == "v1.2.2"


@POSIX
def test_a_pinned_tag_in_pack_json_wins(engine, tmp_path):
    assert pick(engine, tmp_path, {"tag": "v1.2.1"}) == "v1.2.1"


@POSIX
def test_stable_channel_is_the_newest_release(engine, tmp_path):
    assert pick(engine, tmp_path, {"channel": "stable"}) == "v1.2.2"


@POSIX
def test_edge_channel_follows_edge(engine, tmp_path):
    assert pick(engine, tmp_path, {"channel": "edge"}) == "v1.3.0-edge.40"


@POSIX
def test_edge_channel_skips_old_edge_tags_the_newest_release_contains(tmp_path):
    """GH-188: v1.3.0-edge.* sorts above v1.2.x-edge.N but predates v1.2.3; with no tag at edge's head it must not win."""
    repo = tmp_path / "engine"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "edge")
    for i, t in enumerate(["v1.3.0-edge.40", "v1.2.3", "v1.2.4-edge.1", None]):
        (repo / "grove.py").write_text(str(i))
        git(repo, "add", "grove.py")
        git(repo, "commit", "-q", "-m", t or "untagged head")
        if t:
            git(repo, "tag", t)
    git(repo, "update-ref", "refs/remotes/origin/edge", "HEAD")
    assert pick(repo, tmp_path, {"channel": "edge"}) == "v1.2.4-edge.1"


@pytest.mark.skipif(not shutil.which("pwsh"), reason="needs pwsh")
def test_install_ps1_parses():
    cmd = f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{PS1}',[ref]$null,[ref]$e); exit $e.Count"
    assert subprocess.run(["pwsh", "-NoProfile", "-Command", cmd]).returncode == 0


def _stub_curl(tmp_path, marker_dir):
    """A curl on PATH that prints a script which leaves a marker named after what asked for it."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    curl = bin_ / "curl"
    curl.write_text('#!/bin/sh\nfor a; do u="$a"; done\n'
                    'case "$u" in *astral.sh*) n=uv;; *claude.ai*) n=claude;; *) n=other;; esac\n'
                    f'echo "touch {marker_dir}/$n"\n')
    curl.chmod(0o755)
    return bin_


@POSIX
def test_uv_and_claude_installers_really_run(tmp_path):
    """`curl ... | sh` must read the downloaded script: a `</dev/null` there would run nothing."""
    marks = tmp_path / "marks"
    marks.mkdir()
    bin_ = _stub_curl(tmp_path, marks)
    for tool in ("git", "gh", "python3", "sudo"):  # present, so only uv and claude are missing
        (bin_ / tool).write_text("#!/bin/sh\nexit 0\n")
        (bin_ / tool).chmod(0o755)
    for tool in ("sh", "bash", "env", "touch", "basename", "dirname", "id", "cat", "head", "grep", "mkdir"):
        found = shutil.which(tool)
        if found:
            (bin_ / tool).symlink_to(found)
    r = subprocess.run(["bash", str(SH), "--dev", str(tmp_path / "dev"), "acme/team-pack"],
                       capture_output=True, text=True, timeout=60,
                       env={"PATH": str(bin_), "HOME": str(tmp_path)})
    assert (marks / "uv").exists(), r.stdout + r.stderr
    assert (marks / "claude").exists(), r.stdout + r.stderr


@POSIX
def test_existing_engine_is_put_at_the_pinned_tag_again(engine, tmp_path):
    """A second run checks the engine's ref again; a dirty checkout is left alone; no "engine" means untouched."""
    pj = tmp_path / "pack.json"
    pj.write_text(json.dumps({"engine": {"tag": "v1.2.1"}}))
    git(engine, "checkout", "-q", "v1.2.2")

    def ensure():
        return subprocess.run(["bash", "-c", f'GROVE_INSTALL_SOURCE_ONLY=1 . "{SH}"; ensure_engine "{engine}" "{pj}"'],
                              capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})

    def head():
        return subprocess.run(["git", "-C", str(engine), "describe", "--tags", "--exact-match"],
                              capture_output=True, text=True).stdout.strip()
    (engine / "grove.py").write_text("edited")
    r = ensure()
    assert "local changes" in r.stderr and head() == "v1.2.2"
    git(engine, "checkout", "--", "grove.py")
    assert ensure().returncode == 0 and head() == "v1.2.1"
    pj.write_text("{}")
    git(engine, "checkout", "-q", "v1.2.2")
    assert ensure().returncode == 0 and head() == "v1.2.2"
    pj.write_text(json.dumps({"engine": {"tag": "v9.9.9"}}))
    assert ensure().returncode != 0  # a tag that does not exist stops the run


@POSIX
@pytest.mark.parametrize("tags, want", [
    (["v1.2.4-edge.11"], "1.2.4-edge.91"),  # past v1.2.3-edge.90, which an engine from before GH-149 ranks by its counter
    (["v1.2.4-edge.95"], "1.2.4-edge.96"),
    (["v1.2.5-edge.1"], "1.2.5-edge.2"),  # the floor is 1.2.4's alone: other bases still reset
])
def test_edge_counter_for_1_2_4_starts_above_the_old_engines_last(tmp_path, tags, want):
    """GH-188: run the workflow's own version step against a throwaway repo."""
    import re
    wf = (CHECKOUT / ".github/workflows/edge-release.yml").read_text()
    step = re.search(r"- name: Compute edge version\n\s+run: \|\n((?:\s{10}.*\n)+)", wf).group(1)
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "package.json").write_text(json.dumps({"version": want.split("-")[0] + "-edge.0"}))
    git(repo, "add", "package.json")
    git(repo, "commit", "-q", "-m", "x")
    for t in tags:
        git(repo, "tag", t)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "jq").write_text('#!/bin/sh\npython3 -c "import json;print(json.load(open(\'package.json\'))[\'version\'])"\n')
    (bin_ / "jq").chmod(0o755)
    out = tmp_path / "env"
    r = subprocess.run(["bash", "-e", "-c", step], cwd=repo, capture_output=True, text=True,
                       env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path), "GITHUB_ENV": str(out)})
    assert r.returncode == 0, r.stderr
    assert f"VERSION={want}\n" in out.read_text()
