"""grove dev-sandbox: this engine against a world of its own. The engine runs from a folder with no
pack above it (as a checkout of the engine does), under the test sandbox's HOME and dev root, and
nothing of those may be read or written by what the command runs."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from conftest import CHECKOUT


@pytest.fixture
def engine(sb) -> Path:
    """A checkout of the engine: its .py files and examples/pack, and no pack.json above it."""
    return make_engine(sb)


def make_engine(sb) -> Path:
    eng = sb.root / "engine"
    eng.mkdir()
    for f in CHECKOUT.glob("grove*.py"):
        shutil.copy2(f, eng / f.name)
    shutil.copytree(CHECKOUT / "examples", eng / "examples")
    sb.env.update({"TMPDIR": str(sb.root / "tmp"), "TMP": str(sb.root / "tmp"), "TEMP": str(sb.root / "tmp")})
    (sb.root / "tmp").mkdir()
    return eng


def run(sb, engine, *args, ok=True):
    import subprocess
    r = subprocess.run([sys.executable, str(engine / "grove.py"), *args], cwd=sb.root, env=sb.env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    if ok is not None:
        assert r.returncode == (0 if ok else r.returncode) and (ok or r.returncode), (r.stdout, r.stderr)
    return r


def root_of(out: str) -> Path:
    line = next(x for x in out.splitlines() if x.startswith("dev-sandbox: "))
    return Path(line.split(" ", 2)[2].split(";")[0].strip())


def test_runs_the_engine_in_a_world_of_its_own_and_removes_it(sb, engine):
    r = run(sb, engine, "dev-sandbox", "--", "info", "--json")
    root = root_of(r.stdout)
    assert not root.exists()  # no --keep: gone
    assert str(engine / "grove.py") in r.stdout and "herdr:" in r.stdout and "grove info --json" in r.stdout
    info = json.loads(r.stdout[r.stdout.index("{"):])
    assert info["dev_root"] == str(root / "dev")
    assert not (sb.home / ".grove").exists() and list(sb.dev.iterdir()) == []  # the test sandbox's own state: untouched


def test_the_sandbox_has_example_repos_as_bare_origins_with_base_clones(sb, engine):
    r = run(sb, engine, "dev-sandbox", "--keep", "--", "info")
    root = root_of(r.stdout)
    try:
        for name in ("my-app", "my-pack"):
            assert (root / "origin" / f"{name}.git" / "HEAD").is_file()
            assert (root / "dev" / name / "main" / "README.md").is_file()
        repos = json.loads((root / "pack" / "repos.json").read_text(encoding="utf-8"))["repos"]
        assert {e["url"] for e in repos} == {str(root / "origin" / f"{n}.git") for n in ("my-app", "my-pack")}
        assert "github.com" not in (root / "pack" / "repos.json").read_text(encoding="utf-8")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_keep_keeps_the_folder_and_the_next_keep_run_reuses_it(sb, engine):
    first = run(sb, engine, "dev-sandbox", "--keep", "--", "info")
    root = root_of(first.stdout)
    try:
        assert root.is_dir() and "built" in first.stdout and "kept" in first.stdout
        (root / "mine.txt").write_text("still here", encoding="utf-8")
        second = run(sb, engine, "dev-sandbox", "--keep", "--", "info")
        assert root_of(second.stdout) == root and "reusing" in second.stdout
        assert (root / "mine.txt").read_text(encoding="utf-8") == "still here"
        third = run(sb, engine, "dev-sandbox", "--", "info")  # without --keep: a folder of its own, the kept one left as it is
        assert root_of(third.stdout) != root and root.is_dir()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_what_it_runs_writes_state_in_the_sandbox_only(sb, engine):
    r = run(sb, engine, "dev-sandbox", "--keep", "--", "flags", "auto", "on")
    root = root_of(r.stdout)
    try:
        assert "flagsAuto" in "".join(p.read_text(encoding="utf-8") for p in root.rglob("config.json"))
        assert not (sb.home / ".grove").exists() and not (sb.home / ".config").exists()
        assert list(sb.dev.iterdir()) == [] and list(sb.origin.iterdir()) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_nothing_of_the_real_environment_reaches_it(sb, engine):
    sb.env.update({"GROVE_DEV_ROOT": str(sb.dev), "JIRA_API_TOKEN": "tok-9f3a", "GH_TOKEN": "tok-9f3a", "HERDR_ENV": "1",
                   "HERDR_PANE_ID": "p1", "GROVE_PACK": str(sb.root / "elsewhere")})
    r = run(sb, engine, "dev-sandbox", "--", "info", "--json")
    root = root_of(r.stdout)
    info = json.loads(r.stdout[r.stdout.index("{"):])
    assert info["dev_root"] == str(root / "dev") and info["dev_root"] != str(sb.dev)
    assert "tok-9f3a" not in r.stdout + r.stderr
    assert str(root / "pack") in r.stdout and "elsewhere" not in r.stdout + r.stderr


def test_the_command_in_it_decides_the_exit_code_and_its_options_are_its_own(sb, engine):
    assert run(sb, engine, "dev-sandbox", "--", "no-such-command", ok=None).returncode == 2
    r = run(sb, engine, "dev-sandbox", "--", "info", "--json")  # --json is info's, not dev-sandbox's
    assert r.returncode == 0
    assert "--keep" in run(sb, engine, "dev-sandbox", "--help").stdout


def test_with_no_command_it_runs_info(sb, engine):
    r = run(sb, engine, "dev-sandbox")
    assert "grove info" in r.stdout and "dev root" in r.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX ownership and symlinks")
def test_a_kept_sandbox_is_private_and_a_planted_one_is_refused(sb, engine):
    first = run(sb, engine, "dev-sandbox", "--keep", "--", "info")
    root = root_of(first.stdout)
    try:
        assert not str(root).startswith(str(sb.root / "tmp")) and str(root).startswith(str(sb.home))  # the user's cache, not the shared temporary folder
        assert (root.stat().st_mode & 0o077) == 0
        target = sb.root / "victim.txt"
        target.write_text("mine", encoding="utf-8")
        shutil.rmtree(root)
        root.symlink_to(sb.root / "elsewhere", target_is_directory=True)  # a planted folder
        (sb.root / "elsewhere").mkdir()
        r = run(sb, engine, "dev-sandbox", "--keep", "--", "info", ok=None)
        assert r.returncode == 1 and "symlink" in r.stderr and target.read_text(encoding="utf-8") == "mine"
        assert list((sb.root / "elsewhere").iterdir()) == []
    finally:
        if root.is_symlink():
            root.unlink()
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="XDG folders are POSIX")
def test_this_machines_xdg_folders_never_reach_the_sandbox(tmp_path, monkeypatch):
    # A machine with XDG_CACHE_HOME set (CI has none) sent a kept sandbox to the real ~/.cache.
    from conftest import Sandbox
    decoy = tmp_path / "decoy"
    for k in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        (decoy / k).mkdir(parents=True)
        monkeypatch.setenv(k, str(decoy / k))
    (tmp_path / "sb").mkdir()
    sb = Sandbox((tmp_path / "sb").resolve())
    assert not any(k in sb.env for k in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"))
    engine = make_engine(sb)
    root = root_of(run(sb, engine, "dev-sandbox", "--keep", "--", "info").stdout)
    try:
        assert str(root).startswith(str(sb.home))
        assert all(list(d.iterdir()) == [] for d in decoy.iterdir())
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skipif(sys.platform == "win32", reason="XDG_RUNTIME_DIR is POSIX")
def test_the_real_bridge_is_never_reachable_from_the_sandbox(tmp_path, monkeypatch):
    # The bridge's secrets and notify sockets default to $XDG_RUNTIME_DIR/grove-bridge/; GM_* name them too.
    from conftest import Sandbox
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "real-run"))
    monkeypatch.setenv("GM_SECRETS_SOCKET", str(tmp_path / "real-run" / "secrets.sock"))
    monkeypatch.setenv("GM_NOTIFY_SOCKET", str(tmp_path / "real-run" / "notify.sock"))
    (tmp_path / "sb").mkdir()
    sb = Sandbox((tmp_path / "sb").resolve())
    assert not any(k.startswith("GM_") for k in sb.env)
    assert Path(sb.env["XDG_RUNTIME_DIR"]).is_relative_to(sb.root) and Path(sb.env["XDG_RUNTIME_DIR"]).is_dir()
