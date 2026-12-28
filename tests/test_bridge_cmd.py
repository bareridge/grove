"""grove bridge: the settings section and its environment, the generated service (dry run), status, and
that a grove user who never runs it sees nothing of it."""
from __future__ import annotations

import os
import json
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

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


def test_the_inbox_setting_is_opt_in():
    assert "GM_INBOX" not in gb.bridge_env({}, {})
    assert gb.bridge_env({"inbox": True}, {})["GM_INBOX"] == "1"
    assert gb.bridge_env({"inbox": False}, {})["GM_INBOX"] == "0"


def test_no_section_changes_nothing_but_the_managed_flag():
    assert gb.bridge_env({}, {"X": "1"}) == {"X": "1", "GM_MANAGED": "1"}


def test_an_unknown_setting_is_refused():
    with pytest.raises(gb.Problem, match="no setting"):
        gb.bridge_env({"alow": []}, {})


@pytest.mark.parametrize("which, needle", [("linux", "ExecStart="), ("mac", "<key>KeepAlive</key>"), ("windows", "<Command>conhost.exe</Command>")])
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


# --- Windows Task Scheduler XML, elevation checks, and groves setting (GH-142) ---

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _parse_task(xml_text: str) -> ET.Element:
    root = ET.fromstring(xml_text)
    assert ET.fromstring(xml_text.encode("utf-16")).tag == root.tag
    return root


def test_windows_task_xml_settings_and_order(monkeypatch):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setenv("USERDOMAIN", "BOX")
    monkeypatch.setenv("USERNAME", "alice")
    text = gb.service_text()
    assert text.startswith('<?xml version="1.0" encoding="UTF-16"?>')
    root = _parse_task(text)
    assert root.attrib["version"] == "1.2"

    trigger = root.find("t:Triggers/t:LogonTrigger", NS)
    assert [c.tag.split("}")[-1] for c in trigger] == ["Enabled", "UserId"]
    assert trigger.findtext("t:Enabled", namespaces=NS) == "true"
    assert trigger.findtext("t:UserId", namespaces=NS) == "BOX\\alice"

    principal = root.find("t:Principals/t:Principal", NS)
    assert [c.tag.split("}")[-1] for c in principal] == ["UserId", "LogonType", "RunLevel"]
    assert principal.findtext("t:UserId", namespaces=NS) == "BOX\\alice"
    assert principal.findtext("t:LogonType", namespaces=NS) == "InteractiveToken"
    assert principal.findtext("t:RunLevel", namespaces=NS) == "LeastPrivilege"

    settings = root.find("t:Settings", NS)
    assert settings.findtext("t:ExecutionTimeLimit", namespaces=NS) == "PT0S"
    assert settings.findtext("t:DisallowStartIfOnBatteries", namespaces=NS) == "false"
    assert settings.findtext("t:StopIfGoingOnBatteries", namespaces=NS) == "false"
    assert settings.findtext("t:MultipleInstancesPolicy", namespaces=NS) == "IgnoreNew"
    assert settings.findtext("t:AllowStartOnDemand", namespaces=NS) == "true"
    assert settings.findtext("t:RestartOnFailure/t:Interval", namespaces=NS) == "PT1M"
    assert settings.findtext("t:RestartOnFailure/t:Count", namespaces=NS) == "3"

    exe = root.find("t:Actions/t:Exec", NS)
    assert exe.findtext("t:Command", namespaces=NS) == "conhost.exe"
    args = exe.findtext("t:Arguments", namespaces=NS)
    assert args.startswith("--headless ") and "grove.py" in args and '"bridge" "run"' in args
    assert exe.findtext("t:WorkingDirectory", namespaces=NS) == str(gb.HERE)


def test_windows_task_xml_omits_user_when_unset_and_escapes(monkeypatch):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.delenv("USERDOMAIN", raising=False)
    root = _parse_task(gb.service_text())
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", NS) is None
    assert root.find("t:Principals/t:Principal/t:UserId", NS) is None

    monkeypatch.setenv("USERDOMAIN", "A&B")
    monkeypatch.setenv("USERNAME", "u<1>")
    monkeypatch.setattr(gb, "HERE", Path("/tmp/a&b/<c>"))
    root = _parse_task(gb.service_text())
    assert root.findtext("t:Triggers/t:LogonTrigger/t:UserId", namespaces=NS) == "A&B\\u<1>"
    assert root.findtext("t:Principals/t:Principal/t:UserId", namespaces=NS) == "A&B\\u<1>"
    assert root.findtext("t:Actions/t:Exec/t:WorkingDirectory", namespaces=NS) == str(Path("/tmp/a&b/<c>"))  # backslashes on Windows


def test_windows_service_install_uses_utf16_xml_and_cleans_up(monkeypatch):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setattr(gb, "is_admin", lambda: True)
    calls = []
    seen_files = []

    def fake_run(args, check=True):
        calls.append(args)
        if "/XML" in args:
            xml_path = Path(args[args.index("/XML") + 1])
            seen_files.append(xml_path)
            raw = xml_path.read_bytes()
            assert raw.startswith(b"\xff\xfe")
            parsed = ET.fromstring(raw.decode("utf-16"))
            assert parsed.findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS) == "PT0S"
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(gb, "run", fake_run)
    gb.service("install")
    assert calls[0] == ["schtasks", "/End", "/TN", gb.NAME]
    assert calls[1][:6] == ["schtasks", "/Create", "/F", "/TN", gb.NAME, "/XML"]
    assert calls[2] == ["schtasks", "/Run", "/TN", gb.NAME]
    assert len(seen_files) == 1 and not seen_files[0].exists()

    # Temp file is still removed when schtasks /Create fails.
    seen_files.clear()

    def failing_run(args, check=True):
        if "/XML" in args:
            seen_files.append(Path(args[args.index("/XML") + 1]))
            raise gb.Problem("boom")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(gb, "run", failing_run)
    with pytest.raises(gb.Problem, match="boom"):
        gb.service("install")
    assert len(seen_files) == 1 and not seen_files[0].exists()


def test_windows_setup_requires_admin_before_changing_anything(monkeypatch):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setattr(gb, "is_admin", lambda: False)
    saved = []
    monkeypatch.setattr(gb.subprocess, "run", lambda *a, **kw: pytest.fail("must not run bun install or schtasks"))
    g = SimpleNamespace(
        config_data=lambda: {},
        save_config_value=lambda k, v: saved.append((k, v)),
    )
    a = SimpleNamespace(allow="me@example.com", dry_run=False)
    with pytest.raises(gb.Problem, match="elevated shell"):
        gb.setup(g, a)
    assert saved == []


def test_windows_setup_dry_run_works_without_admin(monkeypatch, capsys):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setattr(gb, "is_admin", lambda: False)
    monkeypatch.setattr(gb, "detect_wsl_grove", lambda: None)
    monkeypatch.setattr(gb, "old_way", lambda port: "")
    monkeypatch.setattr(gb.shutil, "which", lambda tool: f"/fake/{tool}")
    g = SimpleNamespace(
        config_data=lambda: {},
        save_config_value=lambda *a: pytest.fail("dry run must not save config"),
    )
    a = SimpleNamespace(allow="me@example.com", dry_run=True)
    gb.setup(g, a)
    out = capsys.readouterr().out
    assert '"allow": ["me@example.com"]' in out and "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in out


def test_windows_service_remove_and_restart_admin_checks(monkeypatch):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setattr(gb, "is_admin", lambda: False)
    calls = []
    monkeypatch.setattr(gb, "run", lambda args, check=True: calls.append(args) or SimpleNamespace(returncode=0, stdout="", stderr=""))

    # remove fails without admin when the task is installed
    monkeypatch.setattr(gb, "installed", lambda: True)
    with pytest.raises(gb.Problem, match="elevated shell"):
        gb.service("remove")
    assert calls == []

    # remove succeeds without admin when no task is installed
    monkeypatch.setattr(gb, "installed", lambda: False)
    gb.service("remove")
    assert calls == [["schtasks", "/End", "/TN", gb.NAME], ["schtasks", "/Delete", "/F", "/TN", gb.NAME]]

    # restart works without admin
    calls.clear()
    gb.service("restart")
    assert calls == [["schtasks", "/End", "/TN", gb.NAME], ["schtasks", "/Run", "/TN", gb.NAME]]


def test_groves_setting_serializes_and_env_wins():
    groves = [{"id": "windows", "name": "Windows"}, {"id": "wsl", "name": "WSL", "wsl": True}]
    env = gb.bridge_env({"groves": groves}, {})
    assert env["GM_GROVES"] == json.dumps(groves, separators=(",", ":"))
    assert env["GM_MANAGED"] == "1"

    env_override = gb.bridge_env({"groves": groves}, {"GM_GROVES": '[{"id":"env"}]'})
    assert env_override["GM_GROVES"] == '[{"id":"env"}]'


@pytest.mark.parametrize("bad", [
    [],
    "windows",
    [{}],
    [{"id": "bad id"}],
    [{"id": "windows"}, {"id": "WINDOWS"}],
    ["not-an-object"],
])
def test_invalid_groves_setting_is_refused(bad):
    with pytest.raises(gb.Problem, match="bridge.groves"):
        gb.bridge_env({"groves": bad}, {})


@pytest.mark.parametrize("bad", [[], "bad"])
def test_invalid_groves_ignored_when_gm_groves_env_overrides(bad):
    env = gb.bridge_env({"groves": bad}, {"GM_GROVES": '[{"id":"env"}]'})
    assert env["GM_GROVES"] == '[{"id":"env"}]'
    assert env["GM_MANAGED"] == "1"


def test_status_displays_groves_when_configured_or_from_env(sb, old_bridge):
    groves = [{"id": "windows", "name": "Windows"}, {"id": "wsl", "name": "WSL", "wsl": True}]
    (sb.tool / "config.json").write_text(json.dumps({"bridge": {"port": old_bridge, "groves": groves}}), encoding="utf-8")
    r = sb.grove("bridge", "status")
    assert "groves:  windows, wsl (wsl)" in r.out

    # GM_GROVES env var overrides config.json and says where it came from
    sb.env["GM_GROVES"] = json.dumps([{"id": "dev", "wsl": "Ubuntu"}])
    r = sb.grove("bridge", "status")
    assert "groves:  dev (wsl: Ubuntu) (from GM_GROVES)" in r.out

    # Omitted when unset
    del sb.env["GM_GROVES"]
    (sb.tool / "config.json").write_text(json.dumps({"bridge": {"port": old_bridge}}), encoding="utf-8")
    r = sb.grove("bridge", "status")
    assert "groves:" not in r.out


def test_setup_dry_run_prints_groves_from_config(sb, bun):
    groves = [{"id": "windows", "name": "Windows"}, {"id": "wsl", "name": "WSL", "wsl": True}]
    (sb.tool / "config.json").write_text(json.dumps({"bridge": {"groves": groves}}), encoding="utf-8")
    r = sb.grove("bridge", "setup", "--allow", "me@example.com", "--dry-run")
    assert '"groves": [{"id": "windows", "name": "Windows"}, {"id": "wsl", "name": "WSL", "wsl": true}]' in r.out


def test_detect_wsl_grove(monkeypatch):
    # Off Windows: never calls wsl.exe
    monkeypatch.setattr(gb, "kind", lambda: "linux")
    monkeypatch.setattr(gb.shutil, "which", lambda t: "/usr/bin/wsl.exe")
    monkeypatch.setattr(gb.subprocess, "run", lambda *a, **kw: pytest.fail("must not run wsl.exe off Windows"))
    assert gb.detect_wsl_grove() is None

    # On Windows, missing wsl.exe
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setattr(gb.shutil, "which", lambda t: None)
    assert gb.detect_wsl_grove() is None

    # On Windows, grove found (verifies stdin=DEVNULL)
    monkeypatch.setattr(gb.shutil, "which", lambda t: "C:\\Windows\\System32\\wsl.exe")
    seen_kwargs = []

    def ok_run(args, **kw):
        seen_kwargs.append((args, kw))
        return SimpleNamespace(returncode=0, stdout="/home/alice/.local/bin/grove\n", stderr="")

    monkeypatch.setattr(gb.subprocess, "run", ok_run)
    assert gb.detect_wsl_grove() == {"id": "wsl", "name": "WSL", "wsl": True}
    assert seen_kwargs[0][1]["stdin"] is subprocess.DEVNULL

    # Non-zero exit or timeout returns None
    monkeypatch.setattr(gb.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=""))
    assert gb.detect_wsl_grove() is None

    def timeout_run(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="wsl.exe", timeout=10)

    monkeypatch.setattr(gb.subprocess, "run", timeout_run)
    assert gb.detect_wsl_grove() is None


def _run_windows_setup(monkeypatch, config, isatty=True, answer="", wsl_result=None):
    monkeypatch.setattr(gb, "kind", lambda: "windows")
    monkeypatch.setattr(gb, "is_admin", lambda: True)
    monkeypatch.setattr(gb, "old_way", lambda port: "")
    monkeypatch.setattr(gb, "service", lambda action: None)
    monkeypatch.setattr(gb, "serve_hint", lambda port: "")
    monkeypatch.setattr(gb.shutil, "which", lambda t: f"C:\\bin\\{t}.exe")
    monkeypatch.setattr(gb.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    detect_calls = []
    monkeypatch.setattr(gb, "detect_wsl_grove", lambda: detect_calls.append(1) or wsl_result)
    monkeypatch.setattr(gb.sys, "stdin", SimpleNamespace(isatty=lambda: isatty))

    def fake_input(prompt):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", fake_input)
    saved = {}
    g = SimpleNamespace(config_data=lambda: config, save_config_value=lambda k, v: saved.__setitem__(k, v))
    a = SimpleNamespace(allow="me@example.com", dry_run=False)
    gb.setup(g, a)
    return saved["bridge"], detect_calls


@pytest.mark.parametrize("answer, expect_groves", [
    ("", True),
    ("y", True),
    ("YES", True),
    ("n", False),
])
def test_setup_offers_wsl_grove_interactively(monkeypatch, answer, expect_groves):
    monkeypatch.delenv("GM_GROVE", raising=False)
    wsl = {"id": "wsl", "name": "WSL", "wsl": True}
    section, _ = _run_windows_setup(monkeypatch, {}, isatty=True, answer=answer, wsl_result=wsl)
    if expect_groves:
        assert section["groves"] == [{"id": "windows", "name": "Windows"}, wsl]
    else:
        assert "groves" not in section


def test_setup_wsl_offer_preserves_gm_grove_command(monkeypatch):
    wsl = {"id": "wsl", "name": "WSL", "wsl": True}
    monkeypatch.setenv("GM_GROVE", r"C:\tools\grove.exe")
    section, _ = _run_windows_setup(monkeypatch, {}, isatty=True, answer="y", wsl_result=wsl)
    assert section["groves"] == [
        {"id": "windows", "name": "Windows", "command": [r"C:\tools\grove.exe"]},
        wsl,
    ]

    monkeypatch.delenv("GM_GROVE", raising=False)
    section, _ = _run_windows_setup(monkeypatch, {}, isatty=True, answer="y", wsl_result=wsl)
    assert "command" not in section["groves"][0]


@pytest.mark.parametrize("isatty, answer", [(False, ""), (True, EOFError())])
def test_setup_hints_wsl_grove_when_non_interactive(monkeypatch, capsys, isatty, answer):
    wsl = {"id": "wsl", "name": "WSL", "wsl": True}
    section, _ = _run_windows_setup(monkeypatch, {}, isatty=isatty, answer=answer, wsl_result=wsl)
    assert "groves" not in section
    assert 'To serve both groves, add to config.json "bridge"' in capsys.readouterr().out


def test_setup_skips_wsl_detection_when_groves_already_set(monkeypatch):
    existing = [{"id": "only"}]
    section, detect_calls = _run_windows_setup(
        monkeypatch,
        {"bridge": {"groves": existing}},
        wsl_result={"id": "wsl", "name": "WSL", "wsl": True},
    )
    assert detect_calls == []
    assert section["groves"] == existing

# --- log rotation: bridge.log and the logs/ files stop growing -----------------------------------

def test_rotate_log_caps_bridge_log_and_keeps_two_copies(tmp_path):
    import grove
    log = tmp_path / "bridge.log"
    for n in range(4):
        log.write_bytes(f"gen{n}\n".encode() + b"x" * 100)
        assert grove.rotate_log(log, cap=50, keep=2)
        assert log.stat().st_size == 0
    assert log.with_name("bridge.log.1").read_text().startswith("gen3")
    assert log.with_name("bridge.log.2").read_text().startswith("gen2")
    assert not log.with_name("bridge.log.3").exists()


def test_rotate_log_leaves_a_small_or_missing_file_alone(tmp_path):
    import grove
    log = tmp_path / "queue.log"
    assert not grove.rotate_log(log, cap=50)
    log.write_text("small")
    assert not grove.rotate_log(log, cap=50)
    assert log.read_text() == "small" and not log.with_name("queue.log.1").exists()


def test_a_writer_holding_a_logs_file_keeps_writing_after_rotation(tmp_path):
    import grove
    log = tmp_path / "logs" / "schedule.log"
    log.parent.mkdir()
    with open(log, "a", encoding="utf-8") as out:  # as the detached runner holds it
        out.write("a" * 100 + "\n")
        out.flush()
        assert grove.rotate_log(log, cap=50)
        out.write("after\n")
        out.flush()
    assert log.read_text() == "after\n"
    assert log.with_name("schedule.log.1").read_text().endswith("a" * 100 + "\n")


def test_bridge_logs_follow_restarts_after_a_rotation(monkeypatch, tmp_path, capsys):
    import grove
    log = tmp_path / "bridge.log"
    log.write_text("old line\n" * 20)
    monkeypatch.setattr(gb, "LOG", log)

    def sleep(_):
        if grove.rotate_log(log, cap=10):
            with open(log, "a") as f:
                f.write("fresh\n")
        else:
            raise KeyboardInterrupt

    monkeypatch.setattr(gb.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        gb.logs(None, type("A", (), {"follow": True})())
    assert "fresh" in capsys.readouterr().out


def test_a_child_process_writing_across_a_rotation_leaves_no_gap(tmp_path):
    """The writer is a child that got the log as stdout, as the bridge and the runners do: after
    rotation its next line lands at the new end of the file, not at its old offset (no NULs)."""
    import grove
    log = tmp_path / "bridge.log"
    script = ("import sys,time\n"
              "for i in range(60):\n"
              "    print('line', i, 'x' * 40, flush=True)\n"
              "    time.sleep(0.05)\n")
    with grove.open_log_append(log) as out:
        child = subprocess.Popen([sys.executable, "-c", script], stdout=out, stderr=out)
        rotated = 0
        while child.poll() is None:
            rotated += grove.rotate_log(log, cap=600, keep=2)
            time.sleep(0.1)
        child.wait()
    assert rotated >= 2
    for name in ("bridge.log", "bridge.log.1", "bridge.log.2"):
        data = (tmp_path / name).read_bytes()
        assert b"\x00" not in data, name
    assert log.stat().st_size <= 600 + 100
    # The child may exit slowly enough for one more rotation to follow its last line: that line is then in a kept copy
    # and bridge.log is empty, which is correct. Look for it across the file and its copies.
    assert any(b"line 59" in (tmp_path / name).read_bytes()
               for name in ("bridge.log", "bridge.log.1", "bridge.log.2") if (tmp_path / name).exists())


# grove bridge logs: the tail of bridge.log (-f across a rotation is test_bridge_logs_follow_restarts_after_a_rotation).

def test_logs_without_a_log_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(gb, "LOG", tmp_path / "bridge.log")
    with pytest.raises(gb.Problem, match="No log yet"):
        gb.logs(None, SimpleNamespace(follow=False))


def test_logs_prints_the_last_20000_bytes_from_a_whole_line(tmp_path, monkeypatch, capsys):
    log = tmp_path / "bridge.log"
    log.write_text("first\n" + "x" * 25000 + "\nlast line\n", encoding="utf-8")  # the cut falls inside the long line
    monkeypatch.setattr(gb, "LOG", log)
    gb.logs(None, SimpleNamespace(follow=False))
    assert capsys.readouterr().out.splitlines() == ["last line"]  # print ends a line with \r\n on Windows



FAKE_PAIR = """import os, sys
print("args:", *sys.argv[1:])
print("cwd:", os.getcwd())
print("port:", os.environ.get("GM_PORT"), "public:", os.environ.get("GM_PUBLIC_URL"))
"""


def test_pair_runs_the_pairing_script_with_the_bridges_settings(sb, old_bridge):
    sb._stub("bun", FAKE_PAIR)
    sb.env.pop("GM_PORT", None)
    sb.env["GM_PUBLIC_URL"] = "https://box.example.test"
    (sb.tool / "config.json").write_text(json.dumps({"bridge": {"port": old_bridge}}), encoding="utf-8")
    elsewhere = sb.root / "elsewhere"
    elsewhere.mkdir()
    r = sb.grove("bridge", "pair", cwd=elsewhere)
    assert "args: bridge/mobile/pair.ts --grove" in r.out
    assert f"port: {old_bridge} public: https://box.example.test" in r.out
    assert os.path.realpath(r.out.split("cwd: ")[1].splitlines()[0]) == os.path.realpath(sb.tool)


def test_pair_without_a_bridge_names_the_setup_and_writes_nothing(sb, bun):
    r = sb.grove("bridge", "pair", ok=False)
    assert "grove bridge setup" in r.err and "Traceback" not in r.err
    assert not (sb.tool / "config.json").exists()


def pair_problem(monkeypatch, *, port_answers=True, is_installed=True, bun="bun", result=None) -> str:
    monkeypatch.setattr(gb, "START_WAIT", 0)
    monkeypatch.setattr(gb, "healthy", lambda port: {} if port_answers else None)
    monkeypatch.setattr(gb, "installed", lambda: is_installed)
    monkeypatch.setattr(gb, "find_bun", lambda: bun)
    monkeypatch.setattr(gb.subprocess, "run", lambda *a, **k: result)
    with pytest.raises(gb.Problem) as e:
        gb.pair(SimpleNamespace(config_data=lambda: {}), SimpleNamespace())
    return str(e.value)


def test_pair_says_what_is_wrong_and_what_to_do(monkeypatch):
    assert "grove bridge restart" in pair_problem(monkeypatch, port_answers=False)
    assert "https://bun.sh" in pair_problem(monkeypatch, bun=None)
    failed = SimpleNamespace(returncode=1, stderr="12 | code\nerror: Too much text for a QR code here\n      at encodeQr\n")
    assert pair_problem(monkeypatch, result=failed) == "Bun could not show the code: error: Too much text for a QR code here"


def test_bun_is_found_where_its_installer_puts_it(monkeypatch, tmp_path):
    monkeypatch.setattr(gb.shutil, "which", lambda name: None)
    monkeypatch.setattr(gb.Path, "home", classmethod(lambda cls: tmp_path))
    assert gb.find_bun() is None
    exe = tmp_path / ".bun" / "bin" / ("bun.exe" if gb.kind() == "windows" else "bun")
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    assert gb.find_bun() == str(exe)


@pytest.mark.parametrize("is_installed, starts, ran", [(True, True, True), (True, False, False), (False, True, False)])
def test_pair_waits_for_an_installed_bridge_that_is_starting(monkeypatch, is_installed, starts, ran):
    clock, calls = [0.0], []
    monkeypatch.setattr(gb.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gb.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(gb, "healthy", lambda port: {} if starts and clock[0] >= 3 else None)
    monkeypatch.setattr(gb, "installed", lambda: is_installed)
    monkeypatch.setattr(gb, "find_bun", lambda: "bun")
    monkeypatch.setattr(gb.subprocess, "run", lambda *a, **k: calls.append(a) or SimpleNamespace(returncode=0, stderr=""))
    g, a = SimpleNamespace(config_data=lambda: {}), SimpleNamespace()
    if ran:
        gb.pair(g, a)
    else:
        with pytest.raises(gb.Problem, match="nothing answers" if not is_installed else "grove bridge restart"):
            gb.pair(g, a)
    assert bool(calls) == ran
    assert clock[0] == (0 if not is_installed else 3 if starts else gb.START_WAIT)


def test_pair_exits_non_zero_with_nothing_more_to_say_when_there_is_no_address(sb, old_bridge):
    sb._stub("bun", f"print('Pairing: no address')\nraise SystemExit({gb.NO_ADDRESS})")
    sb.env["GM_PORT"] = str(old_bridge)
    r = sb.grove("bridge", "pair", ok=False)
    assert "Pairing: no address" in r.out and "Bun could not" not in r.err and "Traceback" not in r.err
