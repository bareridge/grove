"""grove notify: against a fake bridge on a Unix socket.

What matters: a message reaches the bridge as the protocol says; with the bridge missing,
off, silent or refusing, grove prints one line and exits 0 (an agent is never blocked), and
--strict says why with its own exit; a hook never fails; and the start prompts carry the
notify line only where the bridge's notify socket is.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or os.name == "nt", reason="the bridge's local socket is a Unix socket")


class FakeBridge:
    """Answers each request with reply(request) (None: reads it and says nothing, then closes)."""

    def __init__(self, path, reply, hold=0.0):
        self.path, self.reply, self.requests, self.hold = path, reply, [], hold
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
                if self.hold:
                    threading.Event().wait(self.hold)
                answer = self.reply(req)
                if answer is not None:
                    conn.sendall((json.dumps(answer) + "\n").encode())

    def close(self):
        self.srv.close()


@pytest.fixture
def sockdir():
    d = Path(tempfile.mkdtemp(prefix="gn", dir="/tmp"))  # short: a Unix socket's path holds 104 bytes on macOS
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def bridge(sockdir):
    made = []

    def make(reply, hold=0.0):
        b = FakeBridge(sockdir / "n.sock", reply, hold)
        made.append(b)
        return b
    yield make
    for b in made:
        b.close()


def notify(sb, sockdir, *args, ok=None, stdin=None):
    sb.env["GROVE_NOTIFY_SOCKET"] = str(sockdir / "n.sock")
    return sb.grove("notify", *args, ok=ok, input=stdin)


def test_a_message_reaches_the_bridge_as_the_protocol_says(sb, sockdir, bridge):
    b = bridge(lambda q: {"ok": True, "id": "msg:1", "devices": 1})
    r = notify(sb, sockdir, "Tests pass", "42 of 42", "--priority", "high", "--link", "https://example.test/run/1", "--tag", "ci")
    assert r.code == 0, r
    q = b.requests[0]
    assert q["op"] == "notify" and q["title"] == "Tests pass" and q["body"] == "42 of 42"
    assert q["priority"] == "high" and q["link"] == "https://example.test/run/1" and q["tag"] == "ci"
    assert isinstance(q["pid"], int) and q["cwd"]
    assert "Sent." in r.out


def test_only_what_was_given_is_sent(sb, sockdir, bridge):
    b = bridge(lambda q: {"ok": True, "id": "msg:1", "devices": 1})
    assert notify(sb, sockdir, "Done").code == 0
    assert set(b.requests[0]) == {"op", "title", "pid", "cwd"}


def test_long_text_is_cut_and_a_title_is_one_line(sb, sockdir, bridge):
    b = bridge(lambda q: {"ok": True, "id": "m", "devices": 1})
    assert notify(sb, sockdir, "a\nb " + "x" * 300, "y" * 2000).code == 0
    q = b.requests[0]
    assert "\n" not in q["title"] and len(q["title"]) <= 120 and len(q["body"]) <= 1000


def test_no_phone_and_duplicates_are_said_plainly(sb, sockdir, bridge):
    bridge(lambda q: {"ok": True, "id": "m", "devices": 0})
    assert "no phone is subscribed" in notify(sb, sockdir, "x").out


def test_duplicate(sb, sockdir, bridge):
    bridge(lambda q: {"ok": True, "id": "m", "duplicate": True, "devices": 1})
    assert "Already sent" in notify(sb, sockdir, "x").out


def test_no_bridge_is_a_warning_and_exit_0(sb, sockdir):
    r = notify(sb, sockdir, "x")
    assert r.code == 0 and "not sent" in r.err and "not reachable" in r.err


def test_strict_gives_the_reason_an_exit(sb, sockdir, bridge):
    assert notify(sb, sockdir, "x", "--strict").code == 22
    bridge(lambda q: {"ok": False, "error": "Too many messages: try again in 25 s.", "retryAfter": 25})
    r = notify(sb, sockdir, "x", "--strict")
    assert r.code == 24 and "Too many messages" in r.err
    assert notify(sb, sockdir, "x").code == 0  # not strict: an agent goes on


def test_a_bridge_that_never_answers_does_not_hold_the_agent(sb, sockdir, bridge, monkeypatch):
    import grove_notify
    b = bridge(lambda q: None)
    with pytest.raises(grove_notify.NotifyError) as e:
        grove_notify.send({"op": "notify", "title": "x"}, sockdir / "n.sock", wait=0.5)
    assert e.value.code == 22
    assert b.requests


def test_garbage_from_the_bridge_is_not_a_crash(sb, sockdir):
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sockdir / "n.sock"))
    srv.listen(1)

    def serve():
        c, _ = srv.accept()
        c.recv(4096)
        c.sendall(b"not json\n")
        c.close()
    threading.Thread(target=serve, daemon=True).start()
    r = notify(sb, sockdir, "x")
    srv.close()
    assert r.code == 0 and "not sent" in r.err


def test_bad_input_is_refused_before_anything_is_sent(sb, sockdir, bridge):
    b = bridge(lambda q: {"ok": True, "devices": 1})
    assert notify(sb, sockdir, "x", "--priority", "loud").code == 2  # argparse's own
    assert notify(sb, sockdir, "x", "--link", "ftp://x").code == 2
    assert notify(sb, sockdir, "x", "--tag", "a b").code == 2
    assert notify(sb, sockdir).code == 2
    assert not b.requests


def test_hook_reads_the_event_and_never_fails(sb, sockdir, bridge):
    b = bridge(lambda q: {"ok": True, "id": "m", "devices": 1})
    ev = json.dumps({"hook_event_name": "Notification", "message": "Claude needs your permission", "cwd": "/dev/r/GH-1-X"})
    assert notify(sb, sockdir, "--hook", stdin=ev).code == 0
    assert b.requests[0]["title"] == "Needs your input" and "GH-1-X" in b.requests[0]["body"] and "permission" in b.requests[0]["body"]
    assert notify(sb, sockdir, "--hook", "Stop", stdin="not json").code == 0
    assert b.requests[1]["title"] == "Finished"
    b.close()
    assert notify(sb, sockdir, "--hook", "Stop", stdin="{}").code == 0  # no bridge: still exit 0


def test_socket_path_follows_the_bridges_rules(tmp_path, monkeypatch):
    import grove_notify
    for k in ("GROVE_NOTIFY_SOCKET", "GM_NOTIFY_SOCKET", "XDG_RUNTIME_DIR", "GM_NOTIFY_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert grove_notify.socket_path() == tmp_path / ".cache/grove-mobile/notify/notify.sock"
    monkeypatch.setenv("GM_NOTIFY_DIR", str(tmp_path / "d"))
    assert grove_notify.socket_path() == tmp_path / "d/notify.sock"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    assert grove_notify.socket_path() == tmp_path / "run/grove-bridge/notify.sock"
    monkeypatch.setenv("GM_NOTIFY_SOCKET", "/a.sock")
    assert str(grove_notify.socket_path()) == "/a.sock"
    monkeypatch.setenv("GROVE_NOTIFY_SOCKET", "/b.sock")
    assert str(grove_notify.socket_path()) == "/b.sock"


@pytest.fixture
def grove_mod(sb, monkeypatch):
    import importlib.util
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_notify_{id(sb)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_no_notify_line_in_the_start_prompt_without_the_socket(sb, grove_mod, monkeypatch):
    monkeypatch.setenv("GROVE_NOTIFY_SOCKET", str(sb.root / "no-such.sock"))
    assert grove_mod.notify_hint() == ""


def test_the_notify_line_where_the_socket_is(sb, grove_mod, monkeypatch):
    sock = sb.root / "notify.sock"
    sock.write_text("", encoding="utf-8")  # stands for the bridge's socket: only its presence is asked
    monkeypatch.setenv("GROVE_NOTIFY_SOCKET", str(sock))
    assert "grove notify" in grove_mod.notify_hint()
    assert "grove approve" in grove_mod.notify_hint()


def test_grove_notify_loads_from_beside_grove_on_an_old_install(sb, grove_mod, monkeypatch):
    monkeypatch.setitem(sys.modules, "grove_notify", None)
    mod = grove_mod.notify_module()
    assert os.path.samefile(mod.__file__, sb.tool / "grove_notify.py")


def test_an_answer_that_is_not_an_object_is_unreachable_like_over_loopback(sb, sockdir, bridge):
    bridge(lambda q: [1])
    r = notify(sb, sockdir, "--strict", "x", ok=None)
    assert r.code == 22 and "cannot read" in r.err
