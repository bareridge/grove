"""grove notify where Windows differs, forced on Linux (pi-ci runs Linux only): no Unix
sockets in Python's socket module, no XDG, no HOME. An agent is still never blocked."""
import json
import socket

import grove_notify
import pytest


def test_no_unix_sockets_is_a_warning_and_exit_0(monkeypatch, capsys):
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)
    a = type("A", (), dict(title="x", body="", priority="", link="", tag="", hook=None, strict=False))()
    assert grove_notify.main(a) == 0
    assert "not sent" in capsys.readouterr().err
    a.strict = True
    assert grove_notify.main(a) == grove_notify.EXIT_UNREACHABLE


def test_the_socket_path_with_no_xdg_and_a_userprofile_home(monkeypatch, tmp_path):
    for k in ("GROVE_NOTIFY_SOCKET", "GM_NOTIFY_SOCKET", "XDG_RUNTIME_DIR", "GM_NOTIFY_DIR", "HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(grove_notify.Path, "home", classmethod(lambda cls: tmp_path))
    assert grove_notify.socket_path() == tmp_path / ".cache" / "grove-mobile" / "notify" / "notify.sock"


def test_a_hook_with_no_stdin_never_raises():
    assert grove_notify.hook_message("Stop", "") == ("Finished", grove_notify.Path.cwd().name)
    assert grove_notify.hook_message("", json.dumps([1]))[0] == "Agent message"
