"""grove bridge: the settings section and its environment, the generated service (dry run), status, and
that a grove user who never runs it sees nothing of it."""
from __future__ import annotations

import os
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import CHECKOUT

sys.path.insert(0, str(CHECKOUT))
import grove_bridge as gb  # noqa: E402


def test_settings_become_variables_and_a_variable_wins():
    env = gb.bridge_env({"allow": ["a@example.com", "b@example.com"], "name": "box", "port": 7400, "previews": True, "vault": False},
                        {"GM_NAME": "from-env"})
    assert env["GM_ALLOW_USERS"] == "a@example.com,b@example.com"
    assert env["GM_NAME"] == "from-env"
    assert (env["GM_PORT"], env["GM_PREVIEW"], env["GM_VAULT"]) == ("7400", "1", "0")
    assert env["GM_MANAGED"] == "1"


def test_no_section_changes_nothing_but_the_managed_flag():
    assert gb.bridge_env({}, {"X": "1"}) == {"X": "1", "GM_MANAGED": "1"}


def test_an_unknown_setting_is_refused():
    with pytest.raises(gb.Problem, match="no setting"):
        gb.bridge_env({"alow": []}, {})


@pytest.mark.parametrize("which, needle", [("linux", "ExecStart="), ("mac", "<key>KeepAlive</key>"), ("windows", "conhost.exe --headless")])
def test_the_service_each_system_gets(monkeypatch, which, needle):
    monkeypatch.setattr(gb, "kind", lambda: which)
    text = gb.service_text()
    assert needle in text and "grove.py" in text and "bridge" in text and "run" in text


def free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def bun(sb):
    sb._stub("bun", "exit 0")
    sb._stub("herdr", "exit 0")
    # a port nothing listens on: a bridge on the machine running the tests must not count as one found here
    sb.env["GM_PORT"] = str(free_port())


def test_setup_dry_run_writes_nothing(sb, bun):
    r = sb.grove("bridge", "setup", "--allow", "me@example.com", "--dry-run")
    assert '"allow": ["me@example.com"]' in r.out and "grove.py" in r.out
    assert not (sb.tool / "config.json").exists()


def test_setup_without_a_login_asks_for_one(sb, bun):
    r = sb.grove("bridge", "setup", "--dry-run", ok=False)
    assert "--allow" in r.err


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True, "herdr": True}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def old_bridge():
    srv = HTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_setup_names_a_bridge_it_finds_and_changes_nothing(sb, bun, old_bridge):
    sb.env["GM_PORT"] = str(old_bridge)
    r = sb.grove("bridge", "setup", "--allow", "me@example.com", ok=False)
    assert "already running" in r.err and "To move over" in r.err
    assert not (sb.tool / "config.json").exists()


def test_status_of_a_running_bridge(sb, old_bridge):
    (sb.tool / "config.json").write_text(json.dumps({"bridge": {"port": old_bridge}}), encoding="utf-8")
    r = sb.grove("bridge", "status")
    assert f"running on port {old_bridge}, herdr connected" in r.out


def test_status_without_setup_says_so_and_writes_nothing(sb):
    r = sb.grove("bridge", "status")
    assert "not set up" in r.out and not (sb.tool / "config.json").exists()


def test_grove_without_the_bridge_never_loads_it(sb):
    code = "import sys; sys.path.insert(0, %r); import grove; assert 'grove_bridge' not in sys.modules" % str(sb.tool)
    r = subprocess.run([sys.executable, "-c", code], env=sb.env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("which, needle", [("linux", 'Environment="PATH='), ("mac", "<key>PATH</key>")])
def test_the_service_finds_bun_where_setup_found_it(monkeypatch, tmp_path, which, needle):
    """systemd and launchd start a service with a minimal PATH, without ~/.bun/bin: the service gets the folder Bun is in."""
    bin_dir = tmp_path / "bunhome" / "bin"
    bin_dir.mkdir(parents=True)
    monkeypatch.setattr(gb, "kind", lambda: which)
    monkeypatch.setattr(gb.shutil, "which", lambda t: str(bin_dir / t) if t == "bun" else None)
    monkeypatch.setenv("PATH", os.pathsep.join(["/usr/bin", "/bin"]))
    text = gb.service_text()
    assert needle in text
    assert gb.service_path().split(os.pathsep) == [str(bin_dir), "/usr/bin", "/bin"]


def test_the_serve_hint_never_takes_over_443(monkeypatch):
    monkeypatch.setattr(gb, "run", lambda args, check=True: type("R", (), {"stdout": "https://box.example.ts.net (Funnel on)\n|-- / proxy http://127.0.0.1:8085\n"})())
    hint = gb.serve_hint(7341)
    assert "--https=7341 7341" in hint and "serve --bg 7341" not in hint


def test_the_serve_hint_when_the_port_is_served_already(monkeypatch):
    monkeypatch.setattr(gb, "run", lambda args, check=True: type("R", (), {"stdout": "https://box.example.ts.net:7341 (tailnet only)\n|-- / proxy http://127.0.0.1:7341\n"})())
    assert "already serves the bridge" in gb.serve_hint(7341)


def test_the_serve_hint_with_443_free(monkeypatch):
    monkeypatch.setattr(gb, "run", lambda args, check=True: type("R", (), {"stdout": "No serve config\n"})())
    assert gb.serve_hint(7341).endswith("tailscale serve --bg 7341")


class RealBridge(BaseHTTPRequestHandler):
    """A real bridge refuses /healthz without the login tailscale serve adds."""
    def do_GET(self):
        self.send_response(401)
        self.end_headers()
        self.wfile.write(b"Open this through tailscale serve")

    def log_message(self, *a):
        pass


@pytest.fixture
def real_bridge():
    srv = HTTPServer(("127.0.0.1", 0), RealBridge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_a_bridge_that_asks_for_a_login_is_running(real_bridge):
    assert gb.healthy(real_bridge) == {}


def test_nothing_on_the_port_is_not_running():
    assert gb.healthy(free_port()) is None


def test_setup_finds_a_real_bridge_started_another_way(sb, bun, real_bridge):
    sb.env["GM_PORT"] = str(real_bridge)
    r = sb.grove("bridge", "setup", "--allow", "me@example.com", ok=False)
    assert "already running" in r.err and "To move over" in r.err
    assert not (sb.tool / "config.json").exists()


def test_status_of_a_real_bridge(sb, real_bridge):
    (sb.tool / "config.json").write_text(json.dumps({"bridge": {"port": real_bridge}}), encoding="utf-8")
    r = sb.grove("bridge", "status")
    assert f"running on port {real_bridge}" in r.out
