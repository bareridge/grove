"""grove send: against a fake `tailscale` (never the real tailnet, never a real phone)."""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import grove_send as gs  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tailscale is a shell script")


def peer(name, os_="android", user=1, online=True, **extra):
    return {"HostName": name, "DNSName": f"{name.lower()}.example.ts.net.", "OS": os_, "UserID": user, "Online": online, **extra}


def status(*peers, state="Running"):
    return {"BackendState": state, "Self": {"HostName": "me", "UserID": 1}, "Peer": {str(i): p for i, p in enumerate(peers)}}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A `tailscale` on PATH: prints the given status, records `file cp` calls, fails with `cp_error` if set."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    state = {"status": status(peer("Phone")), "cp_error": "", "cp_code": 1}
    log = tmp_path / "calls.log"

    def write():
        (tmp_path / "status.json").write_text(json.dumps(state["status"]))
        (tmp_path / "cp_error").write_text(state["cp_error"])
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
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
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
    return gs.send_file(name, kw.pop("config", {}), cwd=tree, by_hand=kw.pop("by_hand", False), **kw)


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


@pytest.mark.parametrize("name", [".env", ".env.local", "id_ed25519", "server.pem", "credentials.json", ".npmrc"])
def test_secret_looking_files_are_refused_even_by_hand(fake, tree, name):
    (tree / name).write_text("x")
    with pytest.raises(gs.SendError, match="secret|credential") as e:
        run(fake, tree, name, by_hand=True)
    assert e.value.code == gs.EXIT_REFUSED
    assert fake["calls"]() == []


def test_secret_folder_is_refused(fake, tree):
    (tree / ".ssh").mkdir()
    (tree / ".ssh" / "config").write_text("x")
    with pytest.raises(gs.SendError, match=r"\.ssh"):
        run(fake, tree, ".ssh/config", by_hand=True)


def test_outside_the_worktree_only_by_hand(fake, tree, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("hi")
    (tree / ".git").mkdir()  # worktree_root falls back to cwd without git; fine either way
    with pytest.raises(gs.SendError, match="outside"):
        run(fake, tree, str(outside))
    assert run(fake, tree, str(outside), by_hand=True) == "Phone"


def test_link_leaving_the_worktree_is_refused(fake, tree, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("hi")
    (tree / "link.txt").symlink_to(outside)
    with pytest.raises(gs.SendError, match="link"):
        run(fake, tree, "link.txt")


def test_big_file_asks_first(fake, tree):
    asked = []
    big = tree / "big.bin"
    big.write_bytes(b"x" * 2048)
    with pytest.raises(gs.SendError, match="limit"):
        run(fake, tree, "big.bin", config={"maxMB": 0})
    assert run(fake, tree, "big.bin", config={"maxMB": 0}, approve=lambda w, d: asked.append(w)) == "Phone"
    assert asked and "big.bin" in asked[0]


def test_denied_approval_sends_nothing(fake, tree):
    (tree / "big.bin").write_bytes(b"x" * 2048)

    def deny(what, detail):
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
        gs.send_file("build.log", {}, cwd=tree, by_hand=False)


def test_no_file_or_a_folder(fake, tree):
    with pytest.raises(gs.SendError, match="no such file"):
        run(fake, tree, "nope")
    with pytest.raises(gs.SendError, match="regular file"):
        run(fake, tree, ".")
