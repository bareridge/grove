"""grove failover: opt-in, the owner's own order, only on a real limit message in a stopped agent's pane,
the old agent confirmed stopped first, no ping-pong, a state that survives a crash."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_accounts import configure
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_limits import fixture
from test_switch import worktree_env  # noqa: F401 (fixture)
from test_switch_agent import kind, started

RULE = {"from": "claude", "to": "agy"}


def sweep(g, **kw):
    return g.failover_sweep(wait=0, **kw)


def limited(monkeypatch, g, text="claude"):
    monkeypatch.setattr(g, "herdr_screen", lambda pane, lines=300: fixture(text))


def state(g):
    return g.failover_state()


def test_off_by_default_nothing_moves_and_the_command_says_how_to_turn_it_on(sb, grove_mod, fakes, worktree_env, monkeypatch):
    limited(monkeypatch, grove_mod)
    assert sweep(grove_mod) == {"failedOver": [], "handedBack": [], "stopped": [], "errors": []}
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert not (grove_mod.STATE_DIR / "failover.json").exists()
    with pytest.raises(grove_mod.Fail, match='no "failover"'):
        grove_mod.cmd_failover(grove_mod.parser().parse_args(["failover"]))


@pytest.mark.parametrize("bad,why", [
    ({"rules": []}, "must be"),
    ({"rules": [{"from": "claude"}]}, "to"),
    ({"rules": [{"from": "claude", "to": "claude"}]}, "account"),
    ({"rules": [{"from": "claude", "to": "agy", "x": 1}]}, "unknown key"),
    ({"rules": [{"from": "claude", "to": "agy", "account": "nope"}]}, "no account"),
    ({"rules": [{"from": "claude", "to": "agy", "handBack": "yes"}]}, "true or false"),
])
def test_a_wrong_failover_config_is_refused_by_name(sb, grove_mod, bad, why):
    configure(sb, failover=bad)
    with pytest.raises(grove_mod.Fail, match=why):
        grove_mod.failover_rules()


def test_a_limited_stopped_agent_fails_over_to_the_owners_choice_only(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    res = sweep(grove_mod)
    assert res["failedOver"] == ["demo/PROJ-5-Thing"]
    assert kind(started(fakes)) == "agy"
    assert grove_mod.recorded_agent(worktree_env) == "agy"
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over" and item["owner"] == "agy"
    assert [e["event"] for e in grove_mod.failover_timeline()] == ["failover"]
    # The old agent was stopped and its pane gone before the new one started.
    close_idx = fakes.calls.index(("herdr", "pane", "close", "w1:p1"))
    start_idx = next(i for i, c in enumerate(fakes.calls) if c[:3] == ("herdr", "agent", "start"))
    assert close_idx < start_idx


def test_no_rule_for_the_agent_no_move(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [{"from": "codex", "to": "agy"}]})
    limited(monkeypatch, grove_mod)
    assert sweep(grove_mod)["failedOver"] == []
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]


@pytest.mark.parametrize("screen,status", [
    ("All good\n> ", "idle"),
    (fixture("lookalikes"), "idle"),  # the words in code, a diff, a chat
    (fixture("claude"), "working"),   # a limit message, but the agent is not stopped
])
def test_no_real_limit_in_a_stopped_pane_no_move(sb, grove_mod, fakes, worktree_env, monkeypatch, screen, status):
    configure(sb, failover={"rules": [RULE]})
    fakes.panes[0]["agent_status"] = status
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: screen)
    assert sweep(grove_mod)["failedOver"] == []
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]


def test_old_agent_that_cannot_be_confirmed_stopped_is_not_switched(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    fakes.panes[0]["agent_status"] = "working"
    # a limit countdown that never stops: still "working" after Escape
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("claude-autoresume"))
    monkeypatch.setattr(grove_mod, "SWITCH_CONFIRM_TIMEOUT", 0.2)
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0.05)
    res = sweep(grove_mod)
    assert res["failedOver"] == [] and "Could not confirm" in res["errors"][0]
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert ("herdr", "pane", "close", "w1:p1") not in fakes.calls
    assert state(grove_mod) == {}


def test_a_pane_that_stays_open_after_close_stops_the_new_agent(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    real = grove_mod.confirm_pane_gone

    def always_open(pane_id, label):
        raise grove_mod.Fail("still open")
    monkeypatch.setattr(grove_mod, "confirm_pane_gone", always_open)
    res = sweep(grove_mod)
    assert "still open" in res["errors"][0]
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert real is not always_open


def test_no_ping_pong_the_next_agent_limited_too_stops_with_one_notification(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE, {"from": "agy", "to": "claude"}]})
    limited(monkeypatch, grove_mod)
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append((t, b)))
    assert sweep(grove_mod)["failedOver"] == ["demo/PROJ-5-Thing"]
    starts = len([c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")])
    # now the agy in the new pane shows a limit too
    new = [p for p in fakes.panes if p.get("agent") == "agy" or p["pane_id"] not in ("w1:p2",)][-1]
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")  # the fake numbers a split pane by count
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("agy"))
    first = sweep(grove_mod)
    second = sweep(grove_mod)
    assert first["failedOver"] == [] and first["stopped"] == ["demo/PROJ-5-Thing"]
    assert second["stopped"] == []
    assert len(sent) == 1
    assert len([c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]) == starts
    (item,) = state(grove_mod).values()
    assert item["phase"] == "exhausted"


def test_hand_back_is_its_own_opt_in(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [{**RULE, "handBackAfter": 1}]})  # no handBack
    limited(monkeypatch, grove_mod)
    sweep(grove_mod, now=1000.0)
    again = sweep(grove_mod, now=1000.0 + 3600)
    assert again["handedBack"] == []


def test_hand_back_waits_for_the_window_and_for_the_turn_to_finish(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 10}]})
    limited(monkeypatch, grove_mod)
    sweep(grove_mod, now=1000.0)
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")  # the fake numbers a split pane by count
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    assert sweep(grove_mod, now=1000.0 + 5 * 60)["handedBack"] == []          # window not over
    new["agent_status"] = "working"
    assert sweep(grove_mod, now=1000.0 + 11 * 60)["handedBack"] == []         # a turn is in progress
    new["agent_status"] = "idle"
    assert sweep(grove_mod, now=1000.0 + 12 * 60)["handedBack"] == ["demo/PROJ-5-Thing"]
    assert kind(started(fakes)) == "claude"
    (item,) = state(grove_mod).values()
    assert item["phase"] == "returned"
    assert [e["event"] for e in grove_mod.failover_timeline()] == ["failover", "handBack"]


def test_limited_again_right_after_a_hand_back_does_not_fail_over_again(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 1}]})
    limited(monkeypatch, grove_mod)
    sweep(grove_mod, now=1000.0)
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")  # the fake numbers a split pane by count
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    assert sweep(grove_mod, now=1000.0 + 120)["handedBack"] == ["demo/PROJ-5-Thing"]
    back = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    back.update(pane_id="w1:p8", agent="claude", agent_status="idle")
    limited(monkeypatch, grove_mod)
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    starts = len([c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")])
    res = sweep(grove_mod, now=1000.0 + 180)
    assert res["failedOver"] == [] and res["stopped"] and len(sent) == 1
    assert len([c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]) == starts


def test_a_crash_halfway_leaves_who_has_the_worktree_and_the_next_sweep_settles_it(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)

    def crash(*a, **k):
        raise KeyboardInterrupt  # killed in the middle of the switch
    real_switch = grove_mod.switch_one
    monkeypatch.setattr(grove_mod, "switch_one", crash)
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0)
    (item,) = state(grove_mod).values()
    assert item["phase"] == "switching" and item["owner"] == "claude" and item["to"] == "agy"
    json.loads((grove_mod.STATE_DIR / "failover.json").read_text())  # whole, not half written
    assert not (grove_mod.STATE_DIR / "failover.json.tmp").exists()

    # the switch had not got as far as stopping claude: its pane is still there, no agy anywhere
    monkeypatch.setattr(grove_mod, "switch_one", real_switch)
    sweep(grove_mod, now=1001.0)
    events = [e["event"] for e in grove_mod.failover_timeline()]
    assert events[0] == "abandoned"
    assert [i["phase"] for i in state(grove_mod).values()] == ["failed-over"]  # and tried again, cleanly


def test_dry_run_touches_nothing(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    assert sweep(grove_mod, dry_run=True)["failedOver"] == ["demo/PROJ-5-Thing"]
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert not (grove_mod.STATE_DIR / "failover.json").exists()


def test_status_json_is_the_timeline_for_the_tui_and_bridge(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    sweep(grove_mod)
    capsys.readouterr()
    grove_mod.cmd_failover(grove_mod.parser().parse_args(["failover", "--status", "--json"]))
    doc = json.loads(capsys.readouterr().out)
    assert doc["rules"][0]["to"] == "agy" and doc["timeline"][0]["event"] == "failover"
    assert next(iter(doc["worktrees"].values()))["owner"] == "agy"


def test_the_real_claude_capture_fails_over_and_hand_back_waits_for_the_reset_it_names(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 1}]})
    # the countdown goes once Escape cancels it
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> " if ("herdr", "pane", "send-keys", pane, "Escape") in fakes.calls else fixture("claude-real"))
    start = _t.mktime((2026, 12, 23, 23, 40, 0, 0, 0, -1))
    assert sweep(grove_mod, now=start)["failedOver"] == ["demo/PROJ-5-Thing"]
    (item,) = state(grove_mod).values()
    assert _t.strftime("%H:%M", _t.localtime(item["resetsAt"])) == "02:50" and item["resetsAt"] > start
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    assert sweep(grove_mod, now=start + 3600)["handedBack"] == []                 # past handBackAfter, before 2:50am
    assert sweep(grove_mod, now=item["resetsAt"] + 60)["handedBack"] == ["demo/PROJ-5-Thing"]
