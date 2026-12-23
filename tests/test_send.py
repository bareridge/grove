"""grove send: against a fake `tailscale` (never the real tailnet, never a real phone)."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import grove_send as gs  # noqa: E402

WIN = os.name == "nt"


def peer(name, os_="android", user=1, online=True, **extra):
    return {"HostName": name, "DNSName": f"{name.lower()}.example.ts.net.", "OS": os_, "UserID": user, "Online": online, **extra}


def status(*peers, state="Running"):
    return {"BackendState": state, "Self": {"HostName": "me", "UserID": 1}, "Peer": {str(i): p for i, p in enumerate(peers)}}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A `tailscale` on PATH: prints the given status, records `file cp` calls, fails with `cp_error` if set."""
    bindir = tmp_path / "fake-ts-bin"
    bindir.mkdir()
    state = {"status": status(peer("Phone")), "cp_error": "", "cp_code": 1}
    log = tmp_path / "calls.log"

    def write():
        (tmp_path / "status.json").write_text(json.dumps(state["status"]))
        (tmp_path / "cp_error").write_text(state["cp_error"])
        if WIN:  # a .bat: grove finds it through PATHEXT, as it would tailscale.exe
            script = bindir / "tailscale.bat"
            fail = f"echo {state['cp_error']}>&2\nexit /b {state['cp_code']}\n" if state["cp_error"] else "exit /b 0\n"
            script.write_text(f"""@echo off
if "%1"=="status" (type "{tmp_path}\\status.json" & exit /b 0)
if not "%1"=="file" exit /b 2
if not "%2"=="cp" exit /b 2
echo %3 %4>> "{log}"
""" + fail)
            return
        script = bindir / "tailscale"
        script.write_text(f"""#!/bin/sh
if [ "$1" = status ]; then cat '{tmp_path}/status.json'; exit 0; fi
if [ "$1" = file ] && [ "$2" = cp ]; then
  echo "$3 $4" >> '{log}'
  if [ -s '{tmp_path}/cp_error' ]; then cat '{tmp_path}/cp_error' >&2; exit {state['cp_code']}; fi
  exit 0
fi
exit 2
""")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    write()
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), os.environ["PATH"]]))
    monkeypatch.setenv("GROVE_NOTIFY_SOCKET", str(tmp_path / "none.sock"))  # no bridge: the note quietly fails
    state["write"] = write
    state["calls"] = lambda: log.read_text().splitlines() if log.exists() else []
    return state


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    (root / "build.log").write_text("ok\n")
    return root


def run(fake, tree, name="build.log", **kw):
    fake["write"]()
    roots = kw.pop("roots", [tree])
    return gs.send_file(name, kw.pop("config", {}), cwd=kw.pop("cwd", tree), by_hand=kw.pop("by_hand", False), roots=roots, **kw)


def test_sends_to_the_only_phone(fake, tree):
    assert run(fake, tree) == "Phone"
    assert fake["calls"]()[0].endswith("phone.example.ts.net.:")


def test_several_phones_need_a_choice_and_never_a_guess(fake, tree):
    fake["status"] = status(peer("Pixel"), peer("Galaxy"))
    with pytest.raises(gs.SendError, match="More than one phone"):
        run(fake, tree)
    assert fake["calls"]() == []
    assert run(fake, tree, to="galaxy") == "Galaxy"
    assert run(fake, tree, config={"device": "Pixel"}) == "Pixel"


def test_only_devices_of_the_same_user(fake, tree):
    fake["status"] = status(peer("Theirs", user=2))
    with pytest.raises(gs.SendError, match="No phone of yours"):
        run(fake, tree)
    with pytest.raises(gs.SendError, match="No device of yours"):
        run(fake, tree, to="Theirs")


def test_laptop_by_name(fake, tree):
    fake["status"] = status(peer("Phone"), peer("Laptop", os_="linux"))
    assert run(fake, tree, to="Laptop") == "Laptop"


def test_offline_phone(fake, tree):
    fake["status"] = status(peer("Phone", online=False))
    with pytest.raises(gs.SendError, match="offline"):
        run(fake, tree)


@pytest.mark.parametrize("name", [".env", ".env.local", "id_ed25519", "server.pem", "credentials.json", "credentials.yml", ".npmrc",
                                  "token.txt", "service-account.json", "secrets.yml"])
def test_secret_looking_files_are_refused_even_by_hand(fake, tree, name):
    (tree / name).write_text("x")
    with pytest.raises(gs.SendError, match="secret|credential") as e:
        run(fake, tree, name, by_hand=True)
    assert e.value.code == gs.EXIT_REFUSED
    assert fake["calls"]() == []


@pytest.mark.parametrize("folder", [".ssh", "secrets", "credentials"])
def test_secret_folder_is_refused(fake, tree, folder):
    (tree / folder).mkdir()
    (tree / folder / "prod.yml").write_text("x")
    with pytest.raises(gs.SendError, match=folder.replace(".", r"\.")):
        run(fake, tree, f"{folder}/prod.yml")
    assert fake["calls"]() == []


def test_by_hand_the_user_may_confirm_a_suspicious_name_an_agent_never(fake, tree):
    (tree / "vault-notes.md").write_text("harmless")
    asked = []
    with pytest.raises(gs.SendError):  # an agent: no choice, even with a confirm in hand
        run(fake, tree, "vault-notes.md", confirm=lambda q: asked.append(q) or True)
    assert not asked
    with pytest.raises(gs.SendError):  # by hand, said no
        run(fake, tree, "vault-notes.md", by_hand=True, confirm=lambda q: False)
    assert fake["calls"]() == []
    assert run(fake, tree, "vault-notes.md", by_hand=True, confirm=lambda q: asked.append(q) or True) == "Phone"
    assert asked and "vault-notes.md" in asked[0]


def test_outside_the_worktree_only_by_hand(fake, tree, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("hi")
    with pytest.raises(gs.SendError, match="outside"):
        run(fake, tree, str(outside))
    assert run(fake, tree, str(outside), by_hand=True, roots=None) == "Phone"


def test_cd_does_not_move_the_worktree(fake, tree, tmp_path):
    """cd into a folder with no git, into another repo, or into another agent's worktree: the file is still not in the allowed worktree."""
    plain = tmp_path / "Documents"
    plain.mkdir()
    (plain / "taxes.txt").write_text("x")
    other_repo = tmp_path / "other"
    other_repo.mkdir()
    (other_repo / "a.txt").write_text("x")
    theirs = tmp_path / "theirs"
    theirs.mkdir()
    (theirs / "b.txt").write_text("x")
    for cwd, name in ((plain, "taxes.txt"), (other_repo, "a.txt"), (theirs, "b.txt")):
        with pytest.raises(gs.SendError, match="outside") as e:
            run(fake, tree, name, cwd=cwd)  # roots: only this agent's worktree
        assert e.value.code == gs.EXIT_REFUSED
    assert fake["calls"]() == []
    assert run(fake, tree, str(tree / "build.log"), cwd=plain) == "Phone"  # its own worktree's file from anywhere is fine


def test_an_agent_with_no_allowed_worktree_sends_nothing(fake, tree):
    with pytest.raises(gs.SendError, match="outside"):
        run(fake, tree, roots=[])


@pytest.mark.skipif(WIN, reason="symlinks need a privilege on Windows")
def test_link_leaving_the_worktree_is_refused(fake, tree, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("hi")
    (tree / "link.txt").symlink_to(outside)
    with pytest.raises(gs.SendError, match="link"):
        run(fake, tree, "link.txt")


@pytest.mark.skipif(WIN or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs file modes and a non-root user")
def test_unreadable_file_has_its_own_error(fake, tree):
    f = tree / "locked.txt"
    f.write_text("x")
    f.chmod(0)
    with pytest.raises(gs.SendError, match="cannot be read") as e:
        run(fake, tree, "locked.txt")
    assert "operator" not in str(e.value)


def test_big_file_asks_first(fake, tree):
    asked = []
    big = tree / "big.bin"
    big.write_bytes(b"x" * 2048)
    with pytest.raises(gs.SendError, match="limit"):
        run(fake, tree, "big.bin", config={"maxMB": 0})
    said = []
    assert run(fake, tree, "big.bin", config={"maxMB": 0}, say=said.append,
               approve=lambda w, d, say=None: asked.append((w, d, say))) == "Phone"
    what, detail, say = asked[0]
    assert "big.bin" not in what and "big.bin" in detail  # a long name must not break the title
    assert say is not None and any("waiting for your approval" in m for m in said)


def test_denied_approval_sends_nothing(fake, tree):
    (tree / "big.bin").write_bytes(b"x" * 2048)

    def deny(what, detail, say=None):
        raise gs.SendError("denied", 20)
    with pytest.raises(gs.SendError):
        run(fake, tree, "big.bin", config={"maxMB": 0}, approve=deny)
    assert fake["calls"]() == []


@pytest.mark.parametrize("err,match", [
    ("Access denied: checking target", "operator"),
    ("file sharing not enabled by tailnet admin", "turned off"),
    ("no route to host", "offline"),
])
def test_clear_errors(fake, tree, err, match):
    fake["cp_error"] = err
    with pytest.raises(gs.SendError, match=match):
        run(fake, tree)


def test_not_running_and_not_installed(fake, tree, monkeypatch):
    fake["status"] = status(peer("Phone"), state="Stopped")
    with pytest.raises(gs.SendError, match="not running"):
        run(fake, tree)
    monkeypatch.setenv("PATH", str(tree))
    with pytest.raises(gs.SendError, match="not installed"):
        gs.send_file("build.log", {}, cwd=tree, by_hand=False, roots=[tree])


def test_no_file_or_a_folder(fake, tree):
    with pytest.raises(gs.SendError, match="no such file"):
        run(fake, tree, "nope")
    with pytest.raises(gs.SendError, match="regular file"):
        run(fake, tree, ".")


# --- grove.py's side: which worktrees an agent may send from, and a refused approval ---------------

@pytest.fixture
def grove_mod(sb, monkeypatch):
    import importlib.util
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_send_{id(sb)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_roots_are_the_panes_own_worktree_when_known(grove_mod, monkeypatch, tmp_path):
    a, b = tmp_path / "GH-1-A", tmp_path / "GH-2-B"
    monkeypatch.setattr(grove_mod, "board_repos", lambda only=None: ["r"])
    monkeypatch.setattr(grove_mod, "board_trees", lambda repos: [("r", a, "x"), ("r", b, "y")])
    snap = {"panes": [{"pane_id": "p1", "workspace_id": "w2"}], "workspaces": [{"workspace_id": "w2", "label": "GH-2-B (r)"}]}
    monkeypatch.setattr(grove_mod, "herdr", lambda *args, **kw: {"snapshot": snap})
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", "p1")
    assert grove_mod.send_roots() == [b]  # not the other agent's worktree
    monkeypatch.setenv("HERDR_PANE_ID", "unknown")
    assert grove_mod.send_roots() == []  # in a pane grove cannot place: nothing is allowed
    monkeypatch.delenv("HERDR_ENV")
    assert grove_mod.send_roots() == [a, b]  # never the base clone's main folder or an unknown repo


def test_a_refused_approval_is_one_line_and_its_exit_code(grove_mod, fake, tree, monkeypatch, capsys):
    import argparse
    fake["write"]()
    (tree / "big.bin").write_bytes(b"x" * 2048)
    secret = grove_mod.secret_module()

    def refuse(*args, **kw):
        raise secret.SecretError("Denied on the phone.", 20)
    monkeypatch.setattr(secret, "approve", refuse)
    monkeypatch.setattr(grove_mod, "config_data", lambda: {"send": {"maxMB": 0}})
    monkeypatch.setattr(grove_mod, "send_roots", lambda: [tree])
    monkeypatch.chdir(tree)
    with pytest.raises(SystemExit) as e:
        grove_mod.cmd_send(argparse.Namespace(file="big.bin", to=None, note=None))
    assert e.value.code == 20
    assert "Denied on the phone." in capsys.readouterr().err
    assert fake["calls"]() == []


def test_by_hand_a_link_and_its_target_are_each_asked_about(fake, tree):
    if WIN:
        pytest.skip("symlinks need a privilege on Windows")
    (tree / "vault-notes.md").write_text("x")
    (tree / "notes.md").symlink_to(tree / "vault-notes.md")
    (tree / "plain.md").write_text("x")
    (tree / "vault-link.md").symlink_to(tree / "plain.md")
    asked = []
    assert run(fake, tree, "notes.md", by_hand=True, confirm=lambda q: asked.append(q) or True) == "Phone"
    assert len(asked) == 1  # only the target looks suspicious
    asked.clear()
    (tree / "vault-a.md").write_text("x")
    (tree / "vault-b.md").symlink_to(tree / "vault-a.md")
    run(fake, tree, "vault-b.md", by_hand=True, confirm=lambda q: asked.append(q) or True)
    assert len(asked) == 2


def test_long_path_keeps_the_approval_detail_short(fake, tree):
    deep = tree
    for _ in range(12):
        deep = deep / ("d" * 45)
    deep.mkdir(parents=True) if not WIN else None
    if WIN:
        pytest.skip("long paths are limited on Windows")
    (deep / "big.bin").write_bytes(b"x" * 2048)
    got = []
    run(fake, tree, str(deep / "big.bin"), config={"maxMB": 0}, approve=lambda w, d, say=None: got.append(d))
    assert len(got[0]) <= 500
