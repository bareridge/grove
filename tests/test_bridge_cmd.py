"""grove bridge: the settings section and its environment, the generated service (dry run), status, and
that a grove user who never runs it sees nothing of it."""
from __future__ import annotations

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


@pytest.fixture
def bun(sb):
    sb._stub("bun", "exit 0")
    sb._stub("herdr", "exit 0")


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
