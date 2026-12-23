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
        (repo / "f").write_text(str(i))
        git(repo, "add", "f")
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


@pytest.mark.skipif(not shutil.which("pwsh"), reason="needs pwsh")
def test_install_ps1_parses():
    cmd = f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{PS1}',[ref]$null,[ref]$e); exit $e.Count"
    assert subprocess.run(["pwsh", "-NoProfile", "-Command", cmd]).returncode == 0
