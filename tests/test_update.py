"""Packs following a channel (or holding at a tag) and `grove update`:
pack.json's "engine", `grove info` / `grove setup status` reporting, `grove update`
end-to-end against a local bare engine origin (upgrade, reinstall on packaging
change, idempotent, --to rollback, held tag, edge channel, --check, refusals,
release notes from gh and git log), and `grove tui`'s update banner.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import CHECKOUT, PACK
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_pack import submodule_world
from test_tui_actions import drive, herdr_env  # noqa: F401 (herdr_env: fixture)

UV_STUB = r'''
import pathlib, sys
with open(pathlib.Path(__file__).resolve().parent / "uv-calls.log", "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
'''


def _run_script(sb, script: Path, *args: str, ok: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=sb.root,
        env=env or sb.env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert (r.returncode == 0) is ok, r.stdout + r.stderr
    return r


def _load_mod(sb, monkeypatch, path: Path, name: str):
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _copy_engine(dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for f in ("grove.py", "grove_update.py", "grove_winswap.py", "grove_fs.py", "grove_profiles.py", "pyproject.toml", "constraints.txt", "uv.lock", ".gitignore"):
        shutil.copy2(CHECKOUT / f, dst / f)
    for d in ("dev", "desk", "claude"):
        if (dst / d).exists():
            shutil.rmtree(dst / d)
        shutil.copytree(CHECKOUT / d, dst / d)


def _channel_world(sb, engine_cfg: dict | None = None) -> tuple[Path, Path, Path]:
    """Build a pack repo whose grove/ is a gitignored clone of a local bare
    engine repo tagged v1.2.0 and v1.2.1 (plus v1.2.2-edge.10). Returns
    (pack_base, engine_in_pack, engine_origin_work)."""
    sb._stub("uv", UV_STUB)
    engine_origin_work = sb.add_repo("engine")
    _copy_engine(engine_origin_work)
    sb.git("add", "-A", cwd=engine_origin_work)
    sb.git("commit", "-q", "-m", "release 1.2.0", cwd=engine_origin_work)
    sb.git("tag", "-a", "v1.2.0", "-m", "Release v1.2.0", cwd=engine_origin_work)

    (engine_origin_work / "notes.txt").write_text("fixes in 1.2.1\n", encoding="utf-8")
    sb.git("add", "notes.txt", cwd=engine_origin_work)
    sb.git("commit", "-q", "-m", "fix: small bug in 1.2.1", cwd=engine_origin_work)
    sb.git("tag", "-a", "v1.2.1", "-m", "Release v1.2.1", cwd=engine_origin_work)

    (engine_origin_work / "edge.txt").write_text("edge work\n", encoding="utf-8")
    sb.git("add", "edge.txt", cwd=engine_origin_work)
    sb.git("commit", "-q", "-m", "feat: edge preview", cwd=engine_origin_work)
    sb.git("tag", "-a", "v1.2.2-edge.10", "-m", "Edge 10", cwd=engine_origin_work)

    sb.git("push", "-q", "origin", "main", "--tags", cwd=engine_origin_work)

    pack = sb.add_repo("team-pack", tracker=None, defaultChange="quick")
    shutil.copytree(PACK, pack, dirs_exist_ok=True)
    pj = json.loads((pack / "pack.json").read_text(encoding="utf-8"))
    if engine_cfg is None:
        pj["engine"] = {"channel": "stable"}
    else:
        pj["engine"] = engine_cfg
    (pack / "pack.json").write_text(json.dumps(pj, indent=2), encoding="utf-8")
    (pack / ".gitignore").write_text(".venv\n/config.json\n/repos.local.json\n/grove/\n", encoding="utf-8")
    (pack / "repos.json").write_text(json.dumps({"repos": sb.repos}), encoding="utf-8")
    sb.git("add", "-A", cwd=pack)
    sb.git("commit", "-q", "-m", "pack with channel engine", cwd=pack)
    sb.git("push", "-q", "origin", "main", cwd=pack)

    engine_dir = pack / "grove"
    sb.git("clone", "-q", str(sb.origin / "engine.git"), str(engine_dir), cwd=pack)
    sb.git("checkout", "-q", "--detach", "v1.2.0", cwd=engine_dir)
    sb.env.pop("GROVE_DEV_ROOT", None)
    return pack, engine_dir, engine_origin_work


def _push_release(sb, work: Path, tag: str, files: dict[str, str], msg: str) -> str:
    sha = sb.commit(work, files, msg)
    sb.git("tag", "-a", tag, "-m", f"Release {tag}", cwd=work)
    sb.git("push", "-q", "origin", "main", f"refs/tags/{tag}", cwd=work)
    return sha


def _set_pack_engine(pack: Path, engine_cfg: dict | None) -> None:
    pj = json.loads((pack / "pack.json").read_text(encoding="utf-8"))
    if engine_cfg is None:
        pj.pop("engine", None)
    else:
        pj["engine"] = engine_cfg
    (pack / "pack.json").write_text(json.dumps(pj, indent=2), encoding="utf-8")


# --- pack.json "engine" validation --------------------------------------------------

@pytest.mark.parametrize("eng", [
    {"channel": "stable"},
    {"channel": "edge"},
    {"tag": "v1.2.1"},
    {"tag": "v1.2.2-edge.74"},
    {"channel": "stable", "url": "https://github.com/acme/grove.git"},
    {"tag": "v1.0.0", "url": "https://github.com/acme/grove.git"},
])
def test_valid_pack_engine_configs(sb, repo, eng):
    pj = json.loads((sb.tool / "pack.json").read_text(encoding="utf-8"))
    pj["engine"] = eng
    (sb.tool / "pack.json").write_text(json.dumps(pj), encoding="utf-8")
    doc = json.loads(sb.grove("info", "--json").out)
    assert doc["engine"]["channel"] == eng.get("channel")
    assert doc["engine"]["tag"] == eng.get("tag")


@pytest.mark.parametrize("eng", [
    "stable",
    {},
    {"channel": ""},
    {"tag": ""},
    {"tag": "   "},
    {"url": "https://github.com/acme/grove.git"},
    {"channel": "stable", "tag": ""},
    {"channel": "nightly"},
    {"tag": "not-a-tag"},
    {"tag": "1.2.1"},
    {"channel": "stable", "tag": "v1.2.1"},
    {"unknown": "x"},
    {"url": 123},
])
def test_malformed_pack_engine_is_refused(sb, repo, eng):
    pj = json.loads((sb.tool / "pack.json").read_text(encoding="utf-8"))
    pj["engine"] = eng
    (sb.tool / "pack.json").write_text(json.dumps(pj), encoding="utf-8")
    r = sb.grove("info", ok=False)
    assert "pack.json" in r.err and "engine" in r.err


# --- grove info ---------------------------------------------------------------------

def test_info_shows_channel_and_release(sb):
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    r = _run_script(sb, engine / "grove.py", "info")
    assert "v1.2.0 (channel: stable)" in r.stdout
    doc = json.loads(_run_script(sb, engine / "grove.py", "info", "--json").stdout)
    assert doc["engine"] == {
        "mode": "channel",
        "channel": "stable",
        "tag": None,
        "release": "v1.2.0",
        "path": str(engine),
    }


def test_info_shows_held_tag_and_warns_on_mismatch(sb):
    pack, engine, _ = _channel_world(sb, {"tag": "v1.2.1"})
    r = _run_script(sb, engine / "grove.py", "info")
    assert "v1.2.0 (held at v1.2.1)" in r.stdout
    assert "engine: v1.2.0, but the pack holds at v1.2.1 (run grove update)" in r.stdout + r.stderr
    doc = json.loads(_run_script(sb, engine / "grove.py", "info", "--json").stdout)
    assert doc["engine"]["mode"] == "tag" and doc["engine"]["tag"] == "v1.2.1" and doc["engine"]["release"] == "v1.2.0"


def test_info_shows_submodule_mode(sb):
    pack, engine = submodule_world(sb)
    r = _run_script(sb, engine / "grove.py", "info")
    assert "(submodule)" in r.stdout
    doc = json.loads(_run_script(sb, engine / "grove.py", "info", "--json").stdout)
    assert doc["engine"]["mode"] == "submodule" and doc["engine"]["channel"] is None and doc["engine"]["tag"] is None


# --- grove update end-to-end --------------------------------------------------------

def test_update_follows_stable_without_touching_pack(sb):
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    pack_head_before = sb.git("rev-parse", "HEAD", cwd=pack)

    r = _run_script(sb, engine / "grove.py", "update")
    assert "Checked out v1.2.1" in r.stdout
    assert "fix: small bug in 1.2.1" in r.stdout
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.1"
    # Packaging files did not change, so uv was not run.
    assert sb.calls("uv") == []
    # setup install ran and wrote <dev>/CLAUDE.md.
    assert (sb.dev / "CLAUDE.md").is_file()
    # The pack repo itself was never modified or committed to.
    assert sb.git("rev-parse", "HEAD", cwd=pack) == pack_head_before
    assert sb.git("status", "--porcelain", cwd=pack) == ""

    # Running again is idempotent.
    r2 = _run_script(sb, engine / "grove.py", "update")
    assert "Already on v1.2.1 (channel: stable)" in r2.stdout


def test_update_reinstalls_when_packaging_changes(sb):
    pack, engine, work = _channel_world(sb, {"channel": "stable"})
    pyproject = (work / "pyproject.toml").read_text(encoding="utf-8")
    _push_release(sb, work, "v1.2.2", {"pyproject.toml": pyproject + "\n# bump\n"}, "bump pyproject")

    r = _run_script(sb, engine / "grove.py", "update")
    assert "Reinstalling grove command" in r.stdout
    assert "pyproject.toml changed" in r.stdout
    uv_calls = sb.calls("uv")
    assert len(uv_calls) == 1
    assert f"tool install --editable --reinstall {engine} --constraints {engine / 'constraints.txt'}" in uv_calls[0]
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.2"

    # Also triggers on constraints.txt change alone.
    constraints = (work / "constraints.txt").read_text(encoding="utf-8")
    _push_release(sb, work, "v1.2.3", {"constraints.txt": constraints + "\n# pin change\n"}, "update constraints")
    r2 = _run_script(sb, engine / "grove.py", "update")
    assert "constraints.txt changed" in r2.stdout
    assert len(sb.calls("uv")) == 2


def test_update_to_goes_back_and_reminds(sb):
    pack, engine, work = _channel_world(sb, {"channel": "stable"})
    pyproject = (work / "pyproject.toml").read_text(encoding="utf-8")
    _push_release(sb, work, "v1.2.2", {"pyproject.toml": pyproject + "\n# 1.2.2\n"}, "release 1.2.2")
    _run_script(sb, engine / "grove.py", "update")
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.2"

    uv_before = len(sb.calls("uv"))
    r = _run_script(sb, engine / "grove.py", "update", "--to", "v1.2.0")
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.0"
    assert len(sb.calls("uv")) == uv_before + 1  # pyproject.toml changed going back
    assert "Rolled back v1.2.2 -> v1.2.0" in r.stdout
    assert 'To stay on v1.2.0, set "engine": {"tag": "v1.2.0"}' in r.stdout + r.stderr


def test_update_held_tag(sb):
    pack, engine, work = _channel_world(sb, {"tag": "v1.2.1"})
    _push_release(sb, work, "v1.2.2", {"more.txt": "newer\n"}, "release 1.2.2")

    r = _run_script(sb, engine / "grove.py", "update")
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.1"
    assert "Checked out v1.2.1" in r.stdout
    # Info no longer warns about mismatch once on the held tag.
    r_info = _run_script(sb, engine / "grove.py", "info")
    assert "but the pack holds at" not in r_info.stdout + r_info.stderr


def test_update_edge_prefers_edge_head_over_older_higher_semver(sb):
    pack, engine, work = _channel_world(sb, {"channel": "edge"})
    # Older v1.3.0-edge.40 on a side commit, then newer v1.2.2-edge.74 on refs/heads/edge.
    sb.git("checkout", "-q", "-b", "side-130", "v1.2.0", cwd=work)
    sb.commit(work, {"old.txt": "130\n"}, "side 1.3.0")
    sb.git("tag", "-a", "v1.3.0-edge.40", "-m", "old 1.3.0 edge", cwd=work)
    sb.git("push", "-q", "origin", "refs/tags/v1.3.0-edge.40", cwd=work)

    sb.git("checkout", "-q", "-b", "edge", "v1.2.2-edge.10", cwd=work)
    sb.commit(work, {"new.txt": "74\n"}, "newer edge 74")
    sb.git("tag", "-a", "v1.2.2-edge.74", "-m", "edge 74", cwd=work)
    sb.git("push", "-q", "origin", "edge", "refs/tags/v1.2.2-edge.74", cwd=work)

    r = _run_script(sb, engine / "grove.py", "update")
    assert "Checked out v1.2.2-edge.74" in r.stdout
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.2-edge.74"


def test_update_edge_with_an_untagged_head_does_not_go_back_to_an_old_tag(sb):
    """GH-188: v1.3.0-edge.40 sorts above v1.2.4-edge.N, but a checkout that already contains it stays put."""
    pack, engine, work = _channel_world(sb, {"channel": "edge"})
    sb.git("checkout", "-q", "-b", "edge", "v1.2.0", cwd=work)
    sb.commit(work, {"old.txt": "130\n"}, "old 1.3.0 edge")
    sb.git("tag", "-a", "v1.3.0-edge.40", "-m", "old 1.3.0 edge", cwd=work)
    sb.commit(work, {"new.txt": "124\n"}, "edge 1.2.4")
    sb.git("tag", "-a", "v1.2.4-edge.5", "-m", "edge 5", cwd=work)
    sb.git("push", "-q", "origin", "edge", "refs/tags/v1.3.0-edge.40", "refs/tags/v1.2.4-edge.5", cwd=work)
    sb.git("fetch", "-q", "--tags", "origin", cwd=engine)
    sb.git("checkout", "-q", "--detach", "v1.2.4-edge.5", cwd=engine)
    sb.commit(work, {"next.txt": "untagged\n"}, "edge head, not yet released")
    sb.git("push", "-q", "origin", "edge", cwd=work)

    r = _run_script(sb, engine / "grove.py", "update")
    assert "Checked out" not in r.stdout, r.stdout
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.4-edge.5"


def test_update_stable_still_goes_back_from_an_edge_build(sb):
    """GH-188: the stay-put rule is for the edge channel; stable moves back to the newest release."""
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    _run_script(sb, engine / "grove.py", "update", "--to", "v1.2.2-edge.10")
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.2-edge.10"
    r = _run_script(sb, engine / "grove.py", "update")
    assert "Already up to date" not in r.stdout, r.stdout
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.1"


def test_update_check_is_read_only(sb):
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    r = _run_script(sb, engine / "grove.py", "update", "--check")
    assert "v1.2.0 (channel: stable)" in r.stdout
    assert "newer release available: v1.2.1" in r.stdout
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.0"
    assert not (sb.home / ".grove" / "engine-update.json").exists()


def test_update_refuses_submodule(sb):
    _, sub_engine = submodule_world(sb)
    r_sub = _run_script(sb, sub_engine / "grove.py", "update", "--to", "v1.2.0", ok=False)
    assert "submodule" in r_sub.stderr


def test_update_refusals(sb):
    # Pack with no "engine" refused.
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    _set_pack_engine(pack, None)
    r_none = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert 'does not set "engine"' in r_none.stderr

    # Restore channel config and test dirty checkout.
    _set_pack_engine(pack, {"channel": "stable"})
    (engine / "grove.py").write_text((engine / "grove.py").read_text(encoding="utf-8") + "\n# edit\n", encoding="utf-8")
    r_dirty = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert "uncommitted changes" in r_dirty.stderr
    sb.git("checkout", "-q", "--", "grove.py", cwd=engine)

    # Unpushed commit refused.
    sb.commit(engine, {"local.txt": "local\n"}, "local commit")
    r_unpushed = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert "not on any remote branch" in r_unpushed.stderr
    sb.git("checkout", "-q", "--detach", "v1.2.0", cwd=engine)

    # Invalid and missing --to tags refused.
    r_bad = _run_script(sb, engine / "grove.py", "update", "--to", "bad!", ok=False)
    assert "Not a release tag" in r_bad.stderr
    r_missing = _run_script(sb, engine / "grove.py", "update", "--to", "v9.9.9", ok=False)
    assert "was not found on origin" in r_missing.stderr


def test_update_refuses_withdrawn_and_local_only_tags(sb):
    pack, engine, work = _channel_world(sb, {"channel": "stable"})
    # Make sure v1.2.1 is fetched locally in engine, then withdraw it from origin.
    sb.git("fetch", "--tags", "origin", cwd=engine)
    assert sb.git("tag", "-l", "v1.2.1", cwd=engine) == "v1.2.1"
    sb.git("push", "-q", "origin", ":refs/tags/v1.2.1", cwd=work)

    r_to = _run_script(sb, engine / "grove.py", "update", "--to", "v1.2.1", ok=False)
    assert "was not found on origin" in r_to.stderr
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.0"

    _set_pack_engine(pack, {"tag": "v1.2.1"})
    r_held = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert "was not found on origin" in r_held.stderr
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.0"

    # A locally created release-shaped tag not on origin is also refused.
    _set_pack_engine(pack, {"channel": "stable"})
    sb.git("tag", "-a", "v9.8.7", "v1.2.1", "-m", "local only", cwd=engine)
    r_local = _run_script(sb, engine / "grove.py", "update", "--to", "v9.8.7", ok=False)
    assert "was not found on origin" in r_local.stderr
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.0"


def _pending_files(sb) -> list[Path]:
    return sorted((sb.home / ".grove").glob("engine-update-pending-*.json"))


def test_update_retries_unfinished_reinstall_and_setup(sb, monkeypatch):
    pack, engine, work = _channel_world(sb, {"channel": "stable"})
    pyproject = (work / "pyproject.toml").read_text(encoding="utf-8")
    _push_release(sb, work, "v1.2.2", {"pyproject.toml": pyproject + "\n# bump\n"}, "bump pyproject for 1.2.2")

    # 1. Fail reinstall after checkout: retry must still run reinstall + setup install.
    failing_uv = (
        "import pathlib, sys\n"
        "with open(pathlib.Path(__file__).resolve().parent / 'uv-calls.log', 'a', encoding='utf-8') as f:\n"
        "    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
        "print('uv boom', file=sys.stderr)\n"
        "sys.exit(1)\n"
    )
    sb._stub("uv", failing_uv)
    r_fail = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert "Reinstall failed" in r_fail.stderr
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.2"
    assert len(_pending_files(sb)) == 1

    sb._stub("uv", UV_STUB)
    r_retry = _run_script(sb, engine / "grove.py", "update")
    assert "Already on" not in r_retry.stdout
    assert "Reinstalled grove command." in r_retry.stdout
    assert "bump pyproject for 1.2.2" in r_retry.stdout
    assert len(sb.calls("uv")) == 2
    assert _pending_files(sb) == []

    # Third run is clean and idempotent.
    r_done = _run_script(sb, engine / "grove.py", "update")
    assert "Already on v1.2.2 (channel: stable)" in r_done.stdout
    assert len(sb.calls("uv")) == 2

    # 2. Fail setup install after reinstall succeeded: retry skips uv and finishes setup.
    _push_release(sb, work, "v1.2.3", {"pyproject.toml": pyproject + "\n# bump 1.2.3\n"}, "bump 1.2.3")
    conv = pack / "dev" / "conventions.md"
    conv_text = conv.read_text(encoding="utf-8")
    conv.unlink()
    r_setup_fail = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert "grove setup install exited" in r_setup_fail.stderr
    assert len(sb.calls("uv")) == 3
    (pending_file,) = _pending_files(sb)
    pending = json.loads(pending_file.read_text(encoding="utf-8"))
    assert pending["reinstall"] is False and pending["setup"] is True

    conv.write_text(conv_text, encoding="utf-8")
    r_setup_retry = _run_script(sb, engine / "grove.py", "update")
    assert "Already on" not in r_setup_retry.stdout
    assert len(sb.calls("uv")) == 3  # reinstall already finished; not re-run
    assert "bump 1.2.3" in r_setup_retry.stdout
    assert _pending_files(sb) == []

    # 3. Repair textual dependency drift even when already on the target tag.
    g = _load_mod(sb, monkeypatch, engine / "grove.py", f"grove_upd_drift_{id(sb)}")
    upd = g.sibling_module("grove_update")
    monkeypatch.setattr(
        g,
        "dependency_drift",
        lambda name="textual": ("9.0.0", "8.2.8", "textual 9.0.0 is installed, but constraints.txt pins 8.2.8"),
    )
    import argparse
    assert upd.main(g, argparse.Namespace(to=None, check=False)) == 0
    assert len(sb.calls("uv")) == 4


def test_rollback_after_failed_setup_reinstalls_older_dependencies(sb):
    pack, engine, work = _channel_world(sb, {"channel": "stable"})
    pyproject = (work / "pyproject.toml").read_text(encoding="utf-8")
    _push_release(sb, work, "v1.2.2", {"pyproject.toml": pyproject + "\n# bump 1.2.2\n"}, "bump 1.2.2")

    # Upgrade v1.2.0 -> v1.2.2: uv reinstall succeeds (installed_sha = v1.2.2), setup install fails.
    conv = pack / "dev" / "conventions.md"
    conv_text = conv.read_text(encoding="utf-8")
    conv.unlink()
    r_fail = _run_script(sb, engine / "grove.py", "update", ok=False)
    assert "grove setup install exited" in r_fail.stderr
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.2"
    assert len(sb.calls("uv")) == 1
    (pending_file,) = _pending_files(sb)
    pending = json.loads(pending_file.read_text(encoding="utf-8"))
    v122_sha = sb.git("rev-parse", "v1.2.2^{commit}", cwd=engine)
    v120_sha = sb.git("rev-parse", "v1.2.0^{commit}", cwd=engine)
    assert pending["from_sha"] == v120_sha and pending["installed_sha"] == v122_sha

    # Roll back to v1.2.0: must compare against installed_sha (v1.2.2), NOT from_sha (v1.2.0), and reinstall.
    conv.write_text(conv_text, encoding="utf-8")
    r_back = _run_script(sb, engine / "grove.py", "update", "--to", "v1.2.0")
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine) == "v1.2.0"
    assert len(sb.calls("uv")) == 2
    assert "Reinstalled grove command." in r_back.stdout
    assert "Rolled back v1.2.2 -> v1.2.0" in r_back.stdout
    assert _pending_files(sb) == []


def test_another_pack_update_preserves_first_packs_pending_work(sb):
    pack_a, engine_a, work = _channel_world(sb, {"channel": "stable"})
    pyproject = (work / "pyproject.toml").read_text(encoding="utf-8")
    _push_release(sb, work, "v1.2.2", {"pyproject.toml": pyproject + "\n# bump 1.2.2\n"}, "bump 1.2.2")

    # Build a second independent pack pointing at the same engine origin.
    pack_b = sb.add_repo("team-pack-b", tracker=None, defaultChange="quick")
    shutil.copytree(PACK, pack_b, dirs_exist_ok=True)
    pj = json.loads((pack_b / "pack.json").read_text(encoding="utf-8"))
    pj["repo"] = "team-pack-b"
    pj["engine"] = {"channel": "stable"}
    (pack_b / "pack.json").write_text(json.dumps(pj, indent=2), encoding="utf-8")
    (pack_b / ".gitignore").write_text(".venv\n/config.json\n/repos.local.json\n/grove/\n", encoding="utf-8")
    (pack_b / "repos.json").write_text(json.dumps({"repos": sb.repos}), encoding="utf-8")
    sb.git("add", "-A", cwd=pack_b)
    sb.git("commit", "-q", "-m", "pack b", cwd=pack_b)
    sb.git("push", "-q", "origin", "main", cwd=pack_b)
    engine_b = pack_b / "grove"
    sb.git("clone", "-q", str(sb.origin / "engine.git"), str(engine_b), cwd=pack_b)
    sb.git("checkout", "-q", "--detach", "v1.2.0", cwd=engine_b)

    # pack-a fails reinstall after checking out v1.2.2.
    failing_uv = (
        "import pathlib, sys\n"
        "with open(pathlib.Path(__file__).resolve().parent / 'uv-calls.log', 'a', encoding='utf-8') as f:\n"
        "    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
        "print('uv boom', file=sys.stderr)\n"
        "sys.exit(1)\n"
    )
    sb._stub("uv", failing_uv)
    r_a_fail = _run_script(sb, engine_a / "grove.py", "update", ok=False)
    assert "Reinstall failed" in r_a_fail.stderr
    assert sb.git("tag", "--points-at", "HEAD", cwd=engine_a) == "v1.2.2"
    (pending_a,) = _pending_files(sb)

    # pack-b updates cleanly: pack-a's pending file must stay intact.
    sb._stub("uv", UV_STUB)
    r_b = _run_script(sb, engine_b / "grove.py", "update")
    assert "Checked out v1.2.2" in r_b.stdout
    assert "Reinstalled grove command." in r_b.stdout
    assert _pending_files(sb) == [pending_a]

    # Retrying pack-a must still finish its reinstall and setup install.
    r_a_retry = _run_script(sb, engine_a / "grove.py", "update")
    assert "Already on" not in r_a_retry.stdout
    assert "Reinstalled grove command." in r_a_retry.stdout
    assert "bump 1.2.2" in r_a_retry.stdout
    assert _pending_files(sb) == []


def test_offline_check_throttled_by_cache(sb, monkeypatch):
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    sb.git("remote", "set-url", "origin", str(sb.root / "nonexistent.git"), cwd=engine)
    g = _load_mod(sb, monkeypatch, engine / "grove.py", f"grove_upd_offline_{id(sb)}")
    upd = g.sibling_module("grove_update")
    calls = []

    def fake_ls_remote(engine_dir, timeout=5):
        calls.append(engine_dir)
        return None

    monkeypatch.setattr(upd, "ls_remote", fake_ls_remote)
    assert upd.check_update(g, max_age=3600, write_cache=True) is None
    assert len(calls) == 1
    cache_file = sb.home / ".grove" / "engine-update.json"
    assert cache_file.is_file()
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cached["latest"] == "" and cached["checked_at"] > 0

    # Second check within max_age returns None without calling ls_remote again.
    assert upd.check_update(g, max_age=3600, write_cache=True) is None
    assert len(calls) == 1


def test_release_notes_uses_gh_when_available(sb, monkeypatch):
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    g = _load_mod(sb, monkeypatch, engine / "grove.py", f"grove_upd_gh_{id(sb)}")
    upd = g.sibling_module("grove_update")
    old_sha = sb.git("rev-parse", "v1.2.0^{commit}", cwd=engine)
    new_sha = sb.git("rev-parse", "v1.2.1^{commit}", cwd=engine)

    monkeypatch.setattr(g, "engine_github_repo", lambda p: "acme/grove")
    monkeypatch.setattr(g, "gh_exe", lambda: "gh")

    def fake_gh(args, cwd=None):
        if args[:2] == ["release", "view"] and args[2] == "v1.2.1":
            return 0, json.dumps({
                "tagName": "v1.2.1",
                "name": "grove v1.2.1",
                "body": "### Fixed\n- Fixed the updater",
                "url": "https://github.com/acme/grove/releases/tag/v1.2.1",
            })
        return 1, ""

    monkeypatch.setattr(g, "gh_run", fake_gh)
    notes = upd.release_notes(g, engine, old_sha, new_sha, "v1.2.0", "v1.2.1", "stable")
    assert "grove v1.2.1" in notes and "Fixed the updater" in notes


# --- grove setup status -------------------------------------------------------------

def test_setup_status_reports_newer_release_without_writing_home(sb):
    pack, engine, _ = _channel_world(sb, {"channel": "stable"})
    out = _run_script(sb, engine / "grove.py", "setup", "status").stdout
    assert "v1.2.0 (channel: stable)" in out
    assert "Newer stable release available: v1.2.1 (run grove update)" in out
    # setup status writes nothing.
    assert not (sb.home / ".grove").exists()

    # Once updated, reports up to date.
    _run_script(sb, engine / "grove.py", "update")
    out2 = _run_script(sb, engine / "grove.py", "setup", "status").stdout
    assert "v1.2.1 (channel: stable, up to date)" in out2

    # Unreachable origin does not crash setup status.
    sb.git("remote", "set-url", "origin", str(sb.root / "nonexistent.git"), cwd=engine)
    out3 = _run_script(sb, engine / "grove.py", "setup", "status").stdout
    assert "could not check for newer releases" in out3


# --- grove tui update banner --------------------------------------------------------

def test_tui_shows_update_banner_when_newer_release_is_out(sb, grove_mod, fakes, herdr_env, monkeypatch):
    g = grove_mod
    fake_board_world(sb, g, fakes, monkeypatch)
    monkeypatch.setitem(g.PACK_ENGINE, "channel", "stable")
    monkeypatch.setattr(
        g,
        "check_engine_update",
        lambda max_age=0, write_cache=False: {"mode": "channel", "channel": "stable", "current": "v1.2.0", "latest": "v1.2.1"},
    )
    seen = {}

    async def go(app, pilot):
        await pilot.pause(0.1)
        seen["info"] = str(app.board_screen.query_one("#info").render())

    drive(g, [go])
    assert "update  grove v1.2.1 (stable) is out (now v1.2.0) · run grove update" in seen["info"]


def test_tui_hides_update_banner_when_up_to_date(sb, grove_mod, fakes, herdr_env, monkeypatch):
    g = grove_mod
    fake_board_world(sb, g, fakes, monkeypatch)
    monkeypatch.setitem(g.PACK_ENGINE, "channel", "stable")
    monkeypatch.setattr(g, "check_engine_update", lambda max_age=0, write_cache=False: None)
    seen = {}

    async def go(app, pilot):
        await pilot.pause(0.1)
        seen["info"] = str(app.board_screen.query_one("#info").render())

    drive(g, [go])
    assert "run grove update" not in seen["info"]


def test_edge_ordering_is_by_version_then_counter(grove_mod):
    import grove_update as gu

    g = grove_mod
    # The counter resets per A.B.C, so v1.3.0-edge.1 is newer than v1.2.3-edge.79.
    tags = {"v1.2.3-edge.79": "a", "v1.3.0-edge.1": "b", "v1.3.0-edge.2": "c"}
    assert gu.latest_for_channel(g, tags, "edge") == ("v1.3.0-edge.2", "c")
    assert gu.is_newer(g, "edge", "v1.2.3-edge.79", "a", "v1.3.0-edge.1", "b")
    assert not gu.is_newer(g, "edge", "v1.3.0-edge.1", "b", "v1.2.3-edge.79", "a")


# --- GH-223: replacing grove's environment on Windows, driven here with a fake uv ----------------

def _winswap():
    spec = importlib.util.spec_from_file_location("grove_winswap_t", CHECKOUT / "grove_winswap.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _swap_job(tmp_path, uv_ok=True, verify_ok=True, setup_ok=True, pending=True):
    env = tmp_path / "tools" / "grove"
    (env / "Scripts").mkdir(parents=True)
    (env / "Scripts" / "marker").write_text("old", encoding="utf-8")
    fake = tmp_path / "fakeuv.py"
    fake.write_text(
        "import pathlib, sys\n"
        f"env = pathlib.Path({str(env)!r})\n"
        f"if not {uv_ok}: (env / 'half').mkdir(parents=True); sys.exit(1)\n"
        "(env / 'Scripts').mkdir(parents=True); (env / 'Scripts' / 'marker').write_text('new')\n", encoding="utf-8")
    ok = tmp_path / "ok.py"
    ok.write_text(f"import sys; sys.exit({0 if verify_ok else 3})\n", encoding="utf-8")
    setup = tmp_path / "setup.py"
    setup.write_text(f"import sys; sys.exit({0 if setup_ok else 4})\n", encoding="utf-8")
    pend = tmp_path / "pending.json"
    if pending:
        pend.write_text(json.dumps({"reinstall": True, "reinstall_reasons": ["x"], "setup": True, "installed_sha": "a"}), encoding="utf-8")
    return env, {"env": str(env), "uv": [sys.executable, str(fake)], "verify": [sys.executable, str(ok)],
                 "setup": [sys.executable, str(setup)], "wait_pids": [], "wait": 3, "log": str(tmp_path / "log" / "u.log"),
                 "to_sha": "b", "pending": str(pend) if pending else "", "restart_bridge": True}


def test_swap_replaces_the_environment_and_starts_the_bridge_again(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path)
    started = []
    assert ws.run_job(job, restart=lambda: (started.append(1), (True, ""))[1])
    assert (env / "Scripts" / "marker").read_text() == "new"
    assert not Path(str(env) + ".old").exists()
    assert not Path(job["pending"]).exists()  # settled: nothing left to do
    assert started == [1]
    assert "done: grove is updated" in Path(job["log"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("fail", ["uv_ok", "verify_ok"])
def test_swap_puts_the_old_environment_back_when_the_new_one_fails(tmp_path, fail):
    ws = _winswap()
    env, job = _swap_job(tmp_path, **{fail: False})
    started = []
    assert not ws.run_job(job, restart=lambda: (started.append(1), (True, ""))[1])
    assert (env / "Scripts" / "marker").read_text() == "old"
    assert not (env / "half").exists() and not Path(str(env) + ".old").exists()
    assert json.loads(Path(job["pending"]).read_text())["reinstall"] is True  # the next grove update retries
    assert started == [1]  # the bridge is back whatever happened
    assert "FAILED" in Path(job["log"]).read_text(encoding="utf-8")


def test_swap_keeps_the_new_environment_when_only_setup_fails(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path, setup_ok=False)
    assert ws.run_job(job, restart=lambda: (True, ""))
    assert (env / "Scripts" / "marker").read_text() == "new"
    pending = json.loads(Path(job["pending"]).read_text())
    assert pending["reinstall"] is False and pending["setup"] is True and pending["installed_sha"] == "b"


def test_swap_restores_an_environment_an_earlier_run_left_aside(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path, uv_ok=False)
    os.rename(env, str(env) + ".old")  # died between the two renames
    assert not ws.run_job(job, restart=lambda: (True, ""))
    assert (env / "Scripts" / "marker").read_text() == "old"


def test_classify_names_what_blocks_and_spares_this_command():
    ws = _winswap()
    env = "C:\\t\\grove"
    P = lambda pid, ppid, name, exe, cmd="": {"pid": pid, "ppid": ppid, "name": name, "exe": exe, "cmd": cmd}
    procs = [P(1, 0, "explorer.exe", "C:\\Windows\\explorer.exe"),
             P(10, 1, "grove.exe", "C:\\bin\\grove.exe", "grove update"),
             P(11, 10, "python.exe", env + "\\Scripts\\python.exe", "python grove.py update"),
             P(20, 1, "python.exe", env + "\\Scripts\\python.exe", "python grove.py bridge run"),
             P(21, 20, "python.exe", env + "\\Scripts\\python.exe", "python grove.py setup status"),
             P(30, 1, "grove.exe", "C:\\bin\\grove.exe", "grove tui")]
    plan = ws.classify(procs, env, ["C:\\bin\\grove.exe"], 11, True)
    assert plan["mine"] == [10, 11]
    assert [p["pid"] for p in plan["bridge"]] == [20, 21]
    assert [p["pid"] for p in plan["others"]] == [30]
    assert "grove tui" in ws.describe(plan["others"][0])
    # no service set up: a bridge run by hand is the person's
    plan = ws.classify(procs, env, ["C:\\bin\\grove.exe"], 11, False)
    assert [p["pid"] for p in plan["others"]] == [20, 21, 30]


def test_swap_a_verify_that_cannot_start_is_a_failure_and_the_old_environment_comes_back(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path)
    job["verify"] = [str(tmp_path / "no-such-python")]
    assert not ws.run_job(job, restart=lambda: (True, ""))
    assert (env / "Scripts" / "marker").read_text() == "old"
    assert not Path(str(env) + ".old").exists()


def test_swap_keeps_the_working_one_of_a_half_built_environment_and_an_old_one(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path, uv_ok=False)
    # an earlier run died during uv: a half-built env beside the good one it moved aside
    os.rename(env, str(env) + ".old")
    (env / "half").mkdir(parents=True)
    ok = tmp_path / "ok.py"
    ok.write_text(f"import sys, pathlib; sys.exit(0 if (pathlib.Path({str(env)!r}) / 'Scripts' / 'marker').exists() else 3)\n", encoding="utf-8")
    assert not ws.run_job(job, restart=lambda: (True, ""))  # uv fails again
    assert (env / "Scripts" / "marker").read_text() == "old"
    assert not (env / "half").exists()


def test_swap_puts_the_engine_back_at_the_release_the_old_environment_was_built_for(tmp_path):
    ws = _winswap()
    repo = tmp_path / "engine"
    repo.mkdir()
    for cmd in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "--allow-empty", "-m", "one"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True)
    old = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "--allow-empty", "-m", "two"], cwd=repo, check=True)
    env, job = _swap_job(tmp_path, uv_ok=False)
    job.update(cwd=str(repo), restore_sha=old)
    assert not ws.run_job(job, restart=lambda: (True, ""))
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip() == old
    assert not Path(job["pending"]).exists()  # nothing half-done to resume


def test_classify_does_not_treat_a_tui_that_started_the_update_as_this_command():
    ws = _winswap()
    env = "C:\\t\\grove"
    P = lambda pid, ppid, name, exe, cmd="": {"pid": pid, "ppid": ppid, "name": name, "exe": exe, "cmd": cmd}
    procs = [P(40, 1, "python.exe", env + "\\Scripts\\python.exe", "python grove.py tui"),
             P(41, 40, "grove.exe", "C:\\bin\\grove.exe", "grove update"),
             P(42, 41, "python.exe", env + "\\Scripts\\python.exe", "python grove.py update")]
    plan = ws.classify(procs, env, ["C:\\bin\\grove.exe"], 42, False)
    assert plan["mine"] == [41, 42]
    assert [p["pid"] for p in plan["others"]] == [40]


def test_classify_reports_a_bridge_that_started_this_command():
    ws = _winswap()
    env = "C:\\t\\grove"
    P = lambda pid, ppid, name, exe, cmd="": {"pid": pid, "ppid": ppid, "name": name, "exe": exe, "cmd": cmd}
    procs = [P(50, 1, "python.exe", env + "\\Scripts\\python.exe", "python grove.py bridge run"),
             P(51, 50, "pwsh.exe", "C:\\pwsh.exe", "pwsh"),
             P(52, 51, "python.exe", env + "\\Scripts\\python.exe", "python grove.py update")]
    plan = ws.classify(procs, env, [], 52, True)
    assert [p["pid"] for p in plan["bridge_above"]] == [50]
    assert ws.classify(procs, env, [], 52, False)["bridge_above"] == []


def test_swap_gives_up_with_nothing_changed_when_grove_update_does_not_exit(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path)
    job.update(wait_pids=[os.getpid()], wait=1)
    assert not ws.run_job(job, restart=lambda: (True, ""))
    assert (env / "Scripts" / "marker").read_text() == "old"
    assert "install was not touched" in Path(job["log"]).read_text(encoding="utf-8")


def test_swap_a_half_built_environment_without_its_packages_is_not_kept(tmp_path):
    ws = _winswap()
    env, job = _swap_job(tmp_path, uv_ok=False)
    os.rename(env, str(env) + ".old")
    (env / "Scripts").mkdir(parents=True)   # a venv killed before uv installed anything
    job["verify"] = [sys.executable, "-c", "pass"]       # it starts
    job["imports"] = ["grove_no_such_dependency"]        # but lacks its packages
    assert not ws.run_job(job, restart=lambda: (True, ""))
    assert (env / "Scripts" / "marker").read_text() == "old"
