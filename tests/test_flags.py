"""GH-39: grove flags, the registry of opt-in changes in config.json, auto opt-in, and the simpleTui flag."""
from __future__ import annotations

import asyncio
import json
import sys

import pytest

from conftest import CHECKOUT, until  # noqa: F401
from test_optin import grove_mod  # noqa: F401 (fixture)

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402


@pytest.fixture
def cfg(grove_mod, sb, monkeypatch):
    """The sandbox's config.json, as grove_mod reads it, and a way to read it back."""
    path = sb.root / "flags-config.json"
    monkeypatch.setattr(grove_mod, "CONFIG_PATH", path)

    def read():
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return path, read


def test_everything_is_off_with_an_empty_config(grove_mod, cfg):
    assert not grove_mod.flag_on("simpleTui")
    rows = grove_mod.flags_list()
    assert [r["key"] for r in rows] == ["simpleTui"] and not rows[0]["on"] and rows[0]["at"] is None
    assert not grove_mod.flags_auto_on()


def test_an_unregistered_key_raises(grove_mod, cfg):
    with pytest.raises(KeyError):
        grove_mod.flag_on("simpleTUI")
    with pytest.raises(KeyError):
        grove_mod.flag_set("nope", True)


def test_on_and_off_record_when_and_who(grove_mod, cfg):
    path, read = cfg
    grove_mod.flag_set("simpleTui", True)
    rec = read()["flags"]["simpleTui"]
    assert rec["on"] is True and rec["by"] == "you" and rec["at"].startswith("20")
    assert grove_mod.flag_on("simpleTui")
    grove_mod.flag_set("simpleTui", False)
    assert not grove_mod.flag_on("simpleTui") and read()["flags"]["simpleTui"]["on"] is False


def test_a_flag_this_engine_does_not_know_is_left_alone(grove_mod, cfg):
    path, read = cfg
    path.write_text(json.dumps({"flags": {"fromNewer": {"on": True, "at": "2099-01-01T00:00:00+00:00", "by": "you"}}}), encoding="utf-8")
    grove_mod.flag_set("simpleTui", True)
    assert read()["flags"]["fromNewer"]["on"] is True
    assert [r["key"] for r in grove_mod.flags_list()] == ["simpleTui"]


def test_auto_turns_on_what_was_never_recorded_and_says_so_once(grove_mod, cfg, monkeypatch, capsys):
    path, read = cfg
    grove_mod.flags_auto_set(True)
    assert read()["flagsAuto"] is True and "flags" not in read()   # turning it on changes no flag by itself
    assert grove_mod.flags_apply_auto() == ["simpleTui"]
    rec = read()["flags"]["simpleTui"]
    assert rec["on"] is True and rec["by"] == "auto"
    grove_mod.flags_announce()
    assert "Turned on: Simple TUI. grove flags to change." in capsys.readouterr().out
    grove_mod.flags_announce()
    assert "Turned on" not in capsys.readouterr().out


def test_a_flag_turned_off_by_hand_stays_off(grove_mod, cfg, monkeypatch):
    path, read = cfg
    grove_mod.flags_auto_set(True)
    grove_mod.flag_set("simpleTui", False)
    assert grove_mod.flags_apply_auto() == []
    assert not grove_mod.flag_on("simpleTui")
    # a flag registered later is turned on, the old one still is not
    monkeypatch.setitem(grove_mod.FLAGS, "later", {"title": "Later", "what": "x", "release": "1.3.0", "where": "grove x"})
    assert grove_mod.flags_apply_auto() == ["later"]
    assert grove_mod.flag_on("later") and not grove_mod.flag_on("simpleTui")


def test_turning_auto_off_changes_no_flag(grove_mod, cfg):
    path, read = cfg
    grove_mod.flags_auto_set(True)
    grove_mod.flags_apply_auto()
    grove_mod.flags_auto_set(False)
    assert "flagsAuto" not in read() and grove_mod.flag_on("simpleTui")


def test_the_commands(sb):
    out = json.loads(sb.grove("flags", "list", "--json").out)
    assert out["version"] == 1 and out["auto"] is False
    assert set(out["flags"][0]) == {"key", "on", "at", "by", "release", "where", "title", "what"}
    assert out["flags"][0]["key"] == "simpleTui" and out["flags"][0]["on"] is False
    sb.grove("flags", "on", "simpleTui")
    row = json.loads(sb.grove("flags", "list", "--json").out)["flags"][0]
    assert row["on"] and row["by"] == "you" and row["at"]
    sb.grove("flags", "off", "simpleTui")
    assert not json.loads(sb.grove("flags", "list", "--json").out)["flags"][0]["on"]
    r = sb.grove("flags", "auto", "on")
    assert "Every new opt-in change will be turned on for you" in r.text
    assert json.loads(sb.grove("flags", "list", "--json").out)["auto"] is True
    sb.grove("flags", "auto", "off")
    sb.grove("flags", "on", "nope", ok=False)


def test_the_tui_follows_the_flag_unless_told(grove_mod, cfg):
    p = grove_mod.parser()

    def classic(*argv):
        return grove_mod.tui_classic(p.parse_args(["tui", *argv]))
    assert classic() is True                      # an empty config: as in 1.1
    assert classic("--simple") is False
    grove_mod.flag_set("simpleTui", True)
    assert classic() is False
    assert classic("--classic") is True
    assert classic("--simple") is False


def test_the_screen_toggles_and_orders_by_when(grove_mod, cfg):
    path, read = cfg

    async def go():
        app = grove_tui.FlagsApp(grove_mod)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause(0.2)
            screen = app.screen
            assert screen.current() == "auto"
            await pilot.press("down")   # disabled headers are skipped
            assert screen.current() == "flag:simpleTui"
            await pilot.press("space")
            await pilot.pause(0.1)
            assert grove_mod.flag_on("simpleTui") and read()["flags"]["simpleTui"]["at"]
            await pilot.press("space")          # still on it: turns it off
            await pilot.pause(0.1)
            assert not grove_mod.flag_on("simpleTui")
            await pilot.press("up")       # back to the top: auto asks first
            await pilot.press("space")
            await until(pilot, lambda: isinstance(app.screen, grove_tui.Confirm), "the confirmation")
            await pilot.press("n")
            await pilot.pause(0.1)
            assert not grove_mod.flags_auto_on()
            await pilot.press("space")
            await until(pilot, lambda: isinstance(app.screen, grove_tui.Confirm), "the confirmation")
            await pilot.press("y")
            await pilot.pause(0.2)
            assert grove_mod.flags_auto_on()
    asyncio.run(go())
