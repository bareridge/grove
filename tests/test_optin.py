"""What Canopy adds stays out of an existing user's way (GH-47): the start
prompts carry the grove secret line only where the bridge's secret broker is
set up, and grove secret runs on an install made before grove_secret.py existed.
The balancing's own opt-in tests are in test_balance."""
from __future__ import annotations

import importlib.util
import os
import sys

import pytest


@pytest.fixture
def grove_mod(sb, monkeypatch):
    """The sandbox's grove.py as a module, with the sandbox's environment."""
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_optin_{id(sb)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_no_secret_line_in_the_start_prompt_without_the_broker(sb, grove_mod, monkeypatch):
    monkeypatch.setenv("GROVE_SECRETS_SOCKET", str(sb.root / "no-such.sock"))
    assert grove_mod.secrets_hint() == ""


def test_the_secret_line_where_the_broker_is_set_up(sb, grove_mod, monkeypatch):
    sock = sb.root / "secrets.sock"
    sock.write_text("", encoding="utf-8")  # stands for the bridge's socket: only its presence is asked
    monkeypatch.setenv("GROVE_SECRETS_SOCKET", str(sock))
    # Where Python has no Unix sockets (Windows) grove secret cannot connect yet, so the prompt does not name it.
    (sb.root / "secrets.sock.tcp").write_text("", encoding="utf-8")  # where Python has no Unix sockets, the loopback file is what is asked
    assert "grove secret run" in grove_mod.secrets_hint()


def test_grove_secret_loads_from_beside_grove_on_an_old_install(sb, grove_mod, monkeypatch):
    monkeypatch.setitem(sys.modules, "grove_secret", None)  # import grove_secret fails, as on an old editable install
    mod = grove_mod.secret_module()
    assert mod.__file__ and os.path.samefile(mod.__file__, sb.tool / "grove_secret.py")


def test_grove_schedule_loads_from_beside_grove_on_an_old_install(sb, grove_mod, monkeypatch):
    monkeypatch.setitem(sys.modules, "grove_schedule", None)
    mod = grove_mod.sibling_module("grove_schedule")
    assert os.path.samefile(mod.__file__, sb.tool / "grove_schedule.py")


# --- the Windows paths, forced on Linux (pi-ci runs Linux only) -----------------------------
# Windows has no os.getloadavg, no XDG_RUNTIME_DIR, and no herdr; a Windows grove
# installed without psutil has none either. Each is taken away here in-process.

def windows_like(sb, grove_mod, monkeypatch, *, psutil: bool = True) -> None:
    monkeypatch.delattr(os, "getloadavg", raising=False)
    for k in ("XDG_RUNTIME_DIR", "GROVE_SECRETS_SOCKET", "GM_SECRETS_SOCKET", "GM_SECRETS_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(grove_mod, "herdr_cli", lambda: None)
    if not psutil:
        monkeypatch.setattr(grove_mod, "psutil", None)


def test_windows_load_has_no_cpu_and_still_decides_room(sb, grove_mod, monkeypatch):
    windows_like(sb, grove_mod, monkeypatch)
    (sb.tool / "config.json").write_text('{"maxAgents": 1}', encoding="utf-8")
    load = grove_mod.machine_load(lenient=True)
    assert load["cpuPercent"] is None and load["agentsRead"] is False and load["agents"] == 0 and load["room"] is True


def test_windows_start_gate_without_limits_measures_nothing(sb, grove_mod, monkeypatch):
    windows_like(sb, grove_mod, monkeypatch, psutil=False)
    monkeypatch.setattr(grove_mod, "machine_load", lambda *a, **k: pytest.fail("a plain start measured the load"))
    a = grove_mod.parser().parse_args(["new-quick", "demo", "Win"])
    assert grove_mod.gate_start(a, "quick") is False


def test_windows_start_gate_with_limits_and_no_psutil_starts_here(sb, grove_mod, monkeypatch, capsys):
    windows_like(sb, grove_mod, monkeypatch, psutil=False)
    (sb.tool / "config.json").write_text('{"maxAgents": 0}', encoding="utf-8")
    a = grove_mod.parser().parse_args(["new-quick", "demo", "Win"])
    assert grove_mod.gate_start(a, "quick") is False
    out = capsys.readouterr().out
    assert "Load not measured" in out and out.isascii()  # a cp1252 console prints it as is


def test_windows_start_prompt_has_no_secret_line(sb, grove_mod, monkeypatch):
    windows_like(sb, grove_mod, monkeypatch)
    monkeypatch.setenv("HOME", str(sb.home))
    monkeypatch.setenv("USERPROFILE", str(sb.home))
    assert grove_mod.secrets_hint() == ""


def test_windows_schedule_room_without_psutil(sb, grove_mod, monkeypatch):
    windows_like(sb, grove_mod, monkeypatch, psutil=False)
    gs = grove_mod.sibling_module("grove_schedule")
    (sb.tool / "config.json").write_text('{"maxAgents": 0}', encoding="utf-8")
    assert gs.room(grove_mod) == (True, "")
    assert gs.pid_alive(grove_mod, sb.root / "no.pid") is False
