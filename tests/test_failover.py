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
    assert sweep(grove_mod) == {"failedOver": [], "handedBack": [], "stopped": [], "unclear": [], "errors": []}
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


def test_a_pane_that_will_not_close_does_not_leave_the_new_split_pane_behind(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    real = grove_mod.herdr

    def stuck(*args, **kw):   # the old pane's close is refused; the new pane's is not
        if args[:3] == ("pane", "close", "w1:p1"):
            raise grove_mod.HerdrError("busy", "pane busy")
        return real(*args, **kw)
    monkeypatch.setattr(grove_mod, "herdr", stuck)
    before = [p["pane_id"] for p in fakes.panes]
    res = sweep(grove_mod)
    assert res["failedOver"] == [] and res["errors"]
    split = [c for c in fakes.calls if c[:3] == ("herdr", "pane", "split")]
    assert len(split) == 1
    assert [p["pane_id"] for p in fakes.panes] == before


@pytest.mark.parametrize("refused_close", [False, True])
def test_a_repeating_pane_close_refusal_is_logged_once(sb, grove_mod, fakes, worktree_env, monkeypatch, refused_close):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    real = grove_mod.herdr

    def stuck(*args, **kw):   # the old pane stays, its close accepted without effect or refused
        if args[:3] == ("pane", "close", "w1:p1"):
            if refused_close:
                raise grove_mod.HerdrError("busy", "pane busy")
            return {}
        return real(*args, **kw)
    monkeypatch.setattr(grove_mod, "herdr", stuck)   # the real confirm_pane_gone runs
    for _ in range(3):
        res = sweep(grove_mod)
        assert res["failedOver"] == [] and len(res["errors"]) <= 1
    events = [e["event"] for e in grove_mod.failover_timeline()]
    assert events == ["refused"]   # once: no "abandoned" and no second refusal
    assert state(grove_mod) == {}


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


# --- the review of #208 ----------------------------------------------------------------

def failed_over(sb, g, fakes, monkeypatch, rule=None, now=1000.0):
    """A worktree failed over to agy at `now`; the agy pane is idle and shows nothing special."""
    configure(sb, failover={"rules": [{**RULE, **(rule or {})}]})
    limited(monkeypatch, g)
    assert sweep(g, now=now)["failedOver"] == ["demo/PROJ-5-Thing"]
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")
    monkeypatch.setattr(g, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    return new


def herdr_down_after(g, monkeypatch, calls):
    """herdr_panes answers `calls` times, then fails as a restarting herdr does."""
    real, n = g.herdr_panes, [0]

    def panes():
        n[0] += 1
        if n[0] > calls:
            raise g.HerdrError("down", "herdr is restarting")
        return real()
    monkeypatch.setattr(g, "herdr_panes", panes)


def test_a_healthy_claude_that_writes_about_limits_is_never_failed_over(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    pane = "● I reworded the usage limit reached message.\n\n  ⚠ is the symbol it prints, then Usage limit reached · and the time\n❯ \n"
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: pane)
    assert sweep(grove_mod)["failedOver"] == []
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]


def test_another_providers_wording_does_not_fail_over_a_claude_pane(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: fixture("agy"))   # agy's message, in a claude pane
    assert sweep(grove_mod)["failedOver"] == []
    fakes.panes[0]["agent_status"] = "working"
    run = grove_mod.switch_candidates("claude", *(grove_mod.herdr("workspace", "list")["workspaces"], grove_mod.herdr_panes()), limited=True)
    assert run == []


def test_exhausted_expires_with_hand_back_on_too(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 60}]})
    key = grove_mod.failover_key("worktree", "demo", worktree_env)
    grove_mod.save_failover_state({key: {"kind": "worktree", "repo": "demo", "path": str(worktree_env), "owner": "claude", "from": "claude",
                                        "to": "agy", "phase": "exhausted", "at": 1000.0, "exhaustedAt": 1000.0, "after": 60, "handBack": True}})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")
    sweep(grove_mod, now=1000.0 + 30 * 60)
    assert key in state(grove_mod)                      # inside the window: still held
    sweep(grove_mod, now=1000.0 + 61 * 60)
    assert state(grove_mod) == {}                       # past it: failover is on again for this worktree


def test_a_herdr_error_is_dont_know_never_gone_for_a_hand_back(sb, grove_mod, fakes, worktree_env, monkeypatch):
    failed_over(sb, grove_mod, fakes, monkeypatch, {"handBack": True, "handBackAfter": 1})
    herdr_down_after(grove_mod, monkeypatch, 1)
    res = sweep(grove_mod, now=1000.0 + 3600)
    assert res["handedBack"] == []
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over"
    assert "dropped" not in [e["event"] for e in grove_mod.failover_timeline()]


def test_a_herdr_error_does_not_settle_or_abandon_a_move_in_flight(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    key = grove_mod.failover_key("worktree", "demo", worktree_env)
    grove_mod.save_failover_state({key: {"kind": "worktree", "repo": "demo", "path": str(worktree_env), "owner": "claude", "from": "claude",
                                        "to": "agy", "phase": "switching", "at": 1000.0, "after": 300, "handBack": False}})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")
    herdr_down_after(grove_mod, monkeypatch, 1)
    sweep(grove_mod, now=1001.0)
    assert state(grove_mod)[key]["phase"] == "switching"
    assert "abandoned" not in [e["event"] for e in grove_mod.failover_timeline()]


def test_hand_back_is_crash_safe_and_settled_from_the_panes(sb, grove_mod, fakes, worktree_env, monkeypatch):
    new = failed_over(sb, grove_mod, fakes, monkeypatch, {"handBack": True, "handBackAfter": 1})
    real_switch = grove_mod.switch_one

    def crash(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(grove_mod, "switch_one", crash)
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0 + 3600)
    (item,) = state(grove_mod).values()
    assert item["phase"] == "handing-back" and item["owner"] == "agy"
    monkeypatch.setattr(grove_mod, "switch_one", real_switch)
    # it died after the old pane closed and the claude had started: panes say claude has it
    fakes.panes[:] = [p for p in fakes.panes if p["pane_id"] != new["pane_id"]] + [
        {"pane_id": "w1:p8", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle", "cwd": str(worktree_env)}]
    sweep(grove_mod, now=1000.0 + 3700)
    (item,) = state(grove_mod).values()
    assert item["phase"] == "returned" and item["owner"] == "claude"
    assert "settled" in [e["event"] for e in grove_mod.failover_timeline()]


def test_hand_back_that_left_no_agent_is_said_once_and_not_retried(sb, grove_mod, fakes, worktree_env, monkeypatch):
    new = failed_over(sb, grove_mod, fakes, monkeypatch, {"handBack": True, "handBackAfter": 1})
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0 + 3600)
    fakes.panes[:] = [p for p in fakes.panes if p["pane_id"] not in (new["pane_id"], "w1:p1")]   # neither agent is there
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: pytest.fail("must not switch again"))
    sweep(grove_mod, now=1000.0 + 3700)
    sweep(grove_mod, now=1000.0 + 3800)
    assert len(sent) == 1
    (item,) = state(grove_mod).values()
    assert item["phase"] == "returned" and item["owner"] is None


def test_watch_goes_on_after_a_herdr_error(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    real = grove_mod.herdr
    calls = {"sweeps": 0}

    def herdr(*a, **k):
        if calls["sweeps"] == 0 and a[:2] == ("workspace", "list"):
            raise grove_mod.HerdrError("down", "herdr is restarting")
        return real(*a, **k)

    def nap(seconds):
        calls["sweeps"] += 1
        if calls["sweeps"] >= 2:
            raise SystemExit  # stop the watch
    monkeypatch.setattr(grove_mod, "herdr", herdr)
    monkeypatch.setattr(grove_mod.time, "sleep", nap)
    with pytest.raises(SystemExit):
        grove_mod.cmd_failover(grove_mod.parser().parse_args(["failover", "--watch", "--interval", "5"]))
    assert "herdr is restarting" in capsys.readouterr().err
    assert kind(started(fakes)) == "agy"   # the second sweep did its work


def test_a_failover_survives_a_herdr_restart_between_sweeps(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    herdr_down_after(grove_mod, monkeypatch, 0)
    with pytest.raises(grove_mod.Fail, match="herdr"):
        sweep(grove_mod)
    assert state(grove_mod) == {}


def test_a_limit_message_left_after_its_reset_does_not_fail_over(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod, "claude-real")
    after = _t.mktime((2026, 12, 24, 3, 30, 0, 0, 0, -1))   # the capture said 2:50am
    assert sweep(grove_mod, now=after)["failedOver"] == []
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]


@pytest.mark.parametrize("after_escape", ["", "raise"])
def test_an_unreadable_screen_is_not_confirmed_stopped(sb, grove_mod, fakes, worktree_env, monkeypatch, after_escape):
    configure(sb, failover={"rules": [RULE]})

    def screen(pane, lines=300):
        if ("herdr", "pane", "send-keys", pane, "Escape") in fakes.calls:
            if after_escape == "raise":
                raise grove_mod.HerdrError("gone", "cannot read the pane")
            return ""
        return fixture("claude")
    monkeypatch.setattr(grove_mod, "herdr_screen", screen)
    monkeypatch.setattr(grove_mod, "SWITCH_CONFIRM_TIMEOUT", 0.2)
    monkeypatch.setattr(grove_mod, "SWITCH_POLL_INTERVAL", 0.05)
    res = sweep(grove_mod)
    assert res["failedOver"] == [] and "Could not confirm" in res["errors"][0]
    assert ("herdr", "pane", "close", "w1:p1") not in fakes.calls


def test_the_agent_that_took_over_being_limited_too_sends_the_one_notice(sb, grove_mod, fakes, worktree_env, monkeypatch):
    new = failed_over(sb, grove_mod, fakes, monkeypatch)        # one rule only: claude -> agy
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append((t, b)))
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("agy"))
    first, second = sweep(grove_mod, now=1100.0), sweep(grove_mod, now=1200.0)
    assert first["stopped"] == ["demo/PROJ-5-Thing"] and second["stopped"] == []
    assert len(sent) == 1 and "out of usage" in sent[0][0]
    assert next(iter(state(grove_mod).values()))["phase"] == "exhausted"


# --- the second review of #208 ---------------------------------------------------------

def same_agent_item(g, path, phase, out_pane=("w1:p1",)):
    key = g.failover_key("worktree", "demo", path)
    g.save_failover_state({key: {"kind": "worktree", "repo": "demo", "path": str(path), "owner": "claude", "from": "claude", "to": "claude",
                                "phase": phase, "at": 1000.0, "after": 300, "handBack": True, "outPane": list(out_pane), "account": "default"}})
    return key


@pytest.mark.parametrize("phase", ["switching", "handing-back"])
def test_a_same_agent_move_settles_by_the_outgoing_pane(sb, grove_mod, fakes, worktree_env, monkeypatch, phase):
    """Two accounts of one agent: from equals to, so the agent kind cannot say who has the worktree: the old pane can."""
    configure(sb, failover={"rules": [{"from": "claude", "to": "claude", "account": "default", "handBack": True}]})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    others = [p for p in fakes.panes if p["pane_id"] == "w1:p2"]
    old = [p for p in fakes.panes if p["pane_id"] == "w1:p1"]
    new = {"pane_id": "w1:p9", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle", "cwd": str(worktree_env)}

    same_agent_item(grove_mod, worktree_env, phase)           # the old pane w1:p1 is still there: the move did not happen
    sweep(grove_mod, now=1001.0)
    held = list(state(grove_mod).values())
    assert [i["phase"] for i in held] == ([] if phase == "switching" else ["failed-over"])

    same_agent_item(grove_mod, worktree_env, phase)           # the old pane is gone and another claude runs: it happened
    fakes.panes[:] = others + [new]
    sweep(grove_mod, now=1002.0)
    (item,) = state(grove_mod).values()
    assert item["phase"] == ("returned" if phase == "handing-back" else "failed-over") and item["owner"] == "claude"

    same_agent_item(grove_mod, worktree_env, phase)           # nothing runs there: said once, never left in limbo
    fakes.panes[:] = others
    sweep(grove_mod, now=1003.0)
    assert "switching" not in [i["phase"] for i in state(grove_mod).values()] and "handing-back" not in [i["phase"] for i in state(grove_mod).values()]
    assert len(sent) == 1
    assert old and new


def test_a_failover_that_left_no_agent_sends_a_notice_like_a_hand_back(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    key = grove_mod.failover_key("worktree", "demo", worktree_env)
    grove_mod.save_failover_state({key: {"kind": "worktree", "repo": "demo", "path": str(worktree_env), "owner": "claude", "from": "claude",
                                        "to": "agy", "phase": "switching", "at": 1000.0, "after": 300, "handBack": False}})
    fakes.panes[:] = [p for p in fakes.panes if p["pane_id"] == "w1:p2"]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    sweep(grove_mod, now=1001.0)
    assert len(sent) == 1


def test_dry_run_lists_a_stopped_worktree_once(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE, {"from": "claude", "to": "codex"}]})
    limited(monkeypatch, grove_mod)
    first = sweep(grove_mod, now=1000.0)
    assert first["failedOver"] == ["demo/PROJ-5-Thing"]
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: fixture("agy"))
    assert sweep(grove_mod, now=1100.0, dry_run=True)["stopped"].count("demo/PROJ-5-Thing") <= 1


def claude_to_claude(sb, **extra):
    configure(sb, failover={"rules": [{"from": "claude", "to": "claude", "account": "default", **extra}]})


def test_a_claude_to_claude_failover_interrupted_before_the_old_pane_closes_is_not_a_move(sb, grove_mod, fakes, worktree_env, monkeypatch):
    claude_to_claude(sb)
    limited(monkeypatch, grove_mod)
    real = grove_mod.switch_one
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0)
    (item,) = state(grove_mod).values()
    assert item["phase"] == "switching" and item["outPane"] == ["w1:p1"]
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: pytest.fail("settling does not switch"))
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")   # no longer limited: nothing new starts
    sweep(grove_mod, now=1001.0)                        # the old pane is still there: nothing happened, nothing held
    assert state(grove_mod) == {}
    assert real is not None


def test_a_claude_to_claude_failover_interrupted_after_the_old_pane_closed_is_settled(sb, grove_mod, fakes, worktree_env, monkeypatch):
    claude_to_claude(sb)
    limited(monkeypatch, grove_mod)
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0)
    # the old pane closed and the new claude (another pane, another account) started, then it died
    fakes.panes[:] = [p for p in fakes.panes if p["pane_id"] != "w1:p1"] + [
        {"pane_id": "w1:p9", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle", "cwd": str(worktree_env)}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")
    sweep(grove_mod, now=1001.0)
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over" and item["owner"] == "claude"


def test_a_claude_to_claude_hand_back_is_settled_by_the_outgoing_pane_before_and_after_it_closes(sb, grove_mod, fakes, worktree_env, monkeypatch):
    claude_to_claude(sb, handBack=True, handBackAfter=1)
    key = same_agent_item(grove_mod, worktree_env, "failed-over", ())
    item = state(grove_mod)[key]
    item.update(handBack=True, after=1)
    grove_mod.save_failover_state({key: item})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda p, lines=300: "ok\n> ")
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0 + 3600)
    (item,) = state(grove_mod).values()
    assert item["phase"] == "handing-back" and item["outPane"] == ["w1:p1"]       # saved before the move
    tried = []

    def refuse(*a, **k):
        tried.append(1)
        raise grove_mod.Fail("not switching: nothing was touched")
    monkeypatch.setattr(grove_mod, "switch_one", refuse)
    sweep(grove_mod, now=1000.0 + 3601)                  # before the close: the pane is there, the hand-back did not happen, so it is tried again
    assert tried and next(iter(state(grove_mod).values()))["phase"] == "failed-over"
    grove_mod.save_failover_state({key: {**item}})
    fakes.panes[:] = [p for p in fakes.panes if p["pane_id"] != "w1:p1"] + [
        {"pane_id": "w1:p9", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "claude", "agent_status": "idle", "cwd": str(worktree_env)}]
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: pytest.fail("settling does not switch"))
    sweep(grove_mod, now=1000.0 + 3602)                  # after: the old pane is gone and a claude runs
    assert next(iter(state(grove_mod).values()))["phase"] == "returned"


def _failed_over(sb, g, fakes, monkeypatch, with_transcript):
    from test_switch_agent import transcript
    if with_transcript:
        transcript(sb, sb.dev / "demo" / "PROJ-5-Thing", [("user", "Build it."), ("assistant", "Done half.")])
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 1}]})
    limited(monkeypatch, g)
    sweep(g, now=1000.0)
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")
    monkeypatch.setattr(g, "herdr_screen", lambda pane, lines=300: "ok\n> ")


def test_hand_back_resumes_the_first_conversation_with_a_one_line_prompt(sb, grove_mod, fakes, worktree_env, monkeypatch):
    from test_switch_agent import SESSION
    _failed_over(sb, grove_mod, fakes, monkeypatch, True)
    (item,) = state(grove_mod).values()
    assert item["session"] == SESSION   # recorded at the failover, from the outgoing pane
    assert sweep(grove_mod, now=1000.0 + 120)["handedBack"] == ["demo/PROJ-5-Thing"]
    call = started(fakes)
    assert kind(call) == "claude"
    assert call[call.index("--resume") + 1] == SESSION
    assert "handoff.md" in call[-1] and "\n" not in call[-1]
    assert grove_mod.failover_timeline()[-1]["resumed"] is True


def test_hand_back_without_the_old_transcript_starts_a_fresh_session(sb, grove_mod, fakes, worktree_env, monkeypatch):
    _failed_over(sb, grove_mod, fakes, monkeypatch, False)
    assert sweep(grove_mod, now=1000.0 + 120)["handedBack"] == ["demo/PROJ-5-Thing"]
    call = started(fakes)
    assert kind(call) == "claude" and "--resume" not in call
    assert call[-1].startswith("Read ") and "handoff.md" in call[-1]
    assert grove_mod.failover_timeline()[-1]["resumed"] is False


def test_a_session_id_that_is_not_one_is_never_passed_to_resume(sb, grove_mod, fakes, worktree_env, monkeypatch):
    _failed_over(sb, grove_mod, fakes, monkeypatch, True)
    (key,) = state(grove_mod)
    items = state(grove_mod)
    items[key]["session"] = "--dangerously-skip-permissions"
    grove_mod.save_failover_state(items)
    sweep(grove_mod, now=1000.0 + 120)
    assert "--resume" not in started(fakes)


def test_only_a_claude_pane_gives_a_session_to_resume(sb, grove_mod, fakes, worktree_env):
    spaces = [{"workspace_id": "w1", "label": "PROJ-5-Thing (demo)"}]
    assert grove_mod.claude_session_there("not-an-id", None) is False
    assert grove_mod.failover_session(spaces, grove_mod.herdr_panes(), "demo", worktree_env, "claude") is not None
    assert grove_mod.failover_session(spaces, grove_mod.herdr_panes(), "demo", worktree_env, "agy") is None


# --- one sweep at a time, and what --status says about who sweeps (GH-212) ---

def run_failover(g, *args):
    g.cmd_failover(g.parser().parse_args(["failover", *args]))


def test_a_sweep_while_another_holds_the_lock_does_nothing(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    import os
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    lock = grove_mod.STATE_DIR / "locks" / "failover.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(str(os.getpid()), encoding="utf-8")   # a live process holds it
    run_failover(grove_mod, "--json")
    assert json.loads(capsys.readouterr().out) == {"busy": True}
    assert not [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert state(grove_mod) == {}
    assert lock.read_text(encoding="utf-8") == str(os.getpid())   # not taken over, not removed


def test_a_lock_left_by_a_dead_sweep_is_taken_over(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    import subprocess, sys
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True).stdout.strip()
    lock = grove_mod.STATE_DIR / "locks" / "failover.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(dead, encoding="utf-8")
    run_failover(grove_mod)
    assert "demo/PROJ-5-Thing" in capsys.readouterr().out
    assert kind(started(fakes)) == "agy"
    assert not lock.exists()


@pytest.mark.parametrize("crash", ["fail", "interrupt"])
def test_a_sweep_that_dies_in_the_middle_releases_the_lock_and_the_next_one_settles(sb, grove_mod, fakes, worktree_env, monkeypatch, crash):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    real = grove_mod.switch_one
    def boom(*a, **kw):
        raise (grove_mod.Fail("herdr: gone") if crash == "fail" else KeyboardInterrupt())
    monkeypatch.setattr(grove_mod, "switch_one", boom)
    with pytest.raises((grove_mod.Fail, KeyboardInterrupt)):
        run_failover(grove_mod)
    assert not (grove_mod.STATE_DIR / "locks" / "failover.lock").exists()
    assert grove_mod.failover_sweep_info()["at"] is not None   # it ended, however
    if crash == "fail":
        assert state(grove_mod) == {}   # refused with the old agent still there and no new one: nothing moved
    else:
        (item,) = state(grove_mod).values()
        assert item["phase"] == "switching"   # left for the next sweep to settle from the panes, as before
    monkeypatch.setattr(grove_mod, "switch_one", real)
    run_failover(grove_mod)   # the next one runs: nobody holds the lock


def test_status_says_whether_something_sweeps_and_when_it_last_did(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    import os, time as _t
    configure(sb, failover={"rules": [RULE]})
    run_failover(grove_mod, "--status")
    seen = capsys.readouterr()
    assert "No sweep has run" in seen.out + seen.err
    limited(monkeypatch, grove_mod)
    run_failover(grove_mod)
    capsys.readouterr()
    run_failover(grove_mod, "--status", "--json")
    sweep_info = json.loads(capsys.readouterr().out)["sweep"]
    assert sweep_info["running"] is False and abs(sweep_info["at"] - _t.time()) < 60
    # a sweep running now
    lock = grove_mod.STATE_DIR / "locks" / "failover.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(str(os.getpid()), encoding="utf-8")
    assert grove_mod.failover_sweep_info()["running"] is True
    lock.unlink()
    # one that ended long ago is said to look abandoned
    (grove_mod.STATE_DIR / "failover-sweep.json").write_text(json.dumps({"at": _t.time() - 3600}), encoding="utf-8")
    assert grove_mod.failover_sweep_info()["at"] < _t.time() - 3000
    (grove_mod.STATE_DIR / "failover-sweep.json").write_text("not json", encoding="utf-8")
    assert grove_mod.failover_sweep_info() == {"running": False, "pid": None, "at": None, "watch": False}


def test_a_dry_run_takes_no_lock_and_records_no_sweep(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    run_failover(grove_mod, "--dry-run")
    assert not (grove_mod.STATE_DIR / "failover-sweep.json").exists()
    assert not (grove_mod.STATE_DIR / "locks").exists()


def test_an_unreadable_herdr_ends_the_sweep_releases_the_lock_and_moves_nothing(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    herdr_down_after(grove_mod, monkeypatch, 0)
    with pytest.raises(grove_mod.Fail, match="herdr"):
        run_failover(grove_mod)
    assert not (grove_mod.STATE_DIR / "locks" / "failover.lock").exists()
    assert state(grove_mod) == {}


# --- notifications: one per move and per hand-back, when the rule says "notify": true (GH-212) ---

def test_notify_is_true_or_false_and_off_by_default(sb, grove_mod):
    configure(sb, failover={"rules": [{**RULE, "notify": "yes"}]})
    with pytest.raises(grove_mod.Fail, match='"notify" is true or false'):
        grove_mod.failover_rules()
    configure(sb, failover={"rules": [RULE]})
    assert grove_mod.failover_rules()[0]["notify"] is False


def test_one_notification_per_move_and_per_hand_back(sb, grove_mod, fakes, worktree_env, monkeypatch):
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append((t, b)))
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 1, "notify": True}]})
    limited(monkeypatch, grove_mod)
    sweep(grove_mod, now=1000.0)
    assert len(sent) == 1 and "moved to" in sent[0][0] and "demo/PROJ-5-Thing" in sent[0][0]
    sweep(grove_mod, now=1000.0)   # nothing new: no second one
    assert len(sent) == 1
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    sweep(grove_mod, now=1000.0 + 120)
    assert len(sent) == 2 and "back on" in sent[1][0]
    assert all("secret" not in t.lower() + b.lower() for t, b in sent)


def test_no_notification_unless_the_rule_asks(sb, grove_mod, fakes, worktree_env, monkeypatch):
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    configure(sb, failover={"rules": [{**RULE, "handBack": True, "handBackAfter": 1}]})
    limited(monkeypatch, grove_mod)
    sweep(grove_mod, now=1000.0)
    assert sent == []


def test_a_notification_that_fails_never_stops_the_sweep_or_undoes_the_move(sb, grove_mod, fakes, worktree_env, monkeypatch):
    configure(sb, failover={"rules": [{**RULE, "notify": True}]})
    limited(monkeypatch, grove_mod)
    monkeypatch.setattr(grove_mod, "notify_module", lambda: (_ for _ in ()).throw(RuntimeError("no phone")))
    assert sweep(grove_mod, now=1000.0)["failedOver"] == ["demo/PROJ-5-Thing"]
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over" and item["owner"] == "agy"


def test_a_move_cut_short_and_settled_later_is_notified_once(sb, grove_mod, fakes, worktree_env, monkeypatch):
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    configure(sb, failover={"rules": [{**RULE, "notify": True}]})
    limited(monkeypatch, grove_mod)
    real = grove_mod.switch_one
    def crash(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(grove_mod, "switch_one", crash)
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=1000.0)
    assert sent == []
    monkeypatch.setattr(grove_mod, "switch_one", real)
    # it died after agy had started and the old pane closed: the panes say agy has it
    fakes.panes[:] = [{"pane_id": "w1:p9", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "agy", "agent_status": "idle", "cwd": str(worktree_env)}]
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    sweep(grove_mod, now=1100.0)
    sweep(grove_mod, now=1200.0)
    assert len(sent) == 1 and "moved to" in sent[0]


# --- a cut-short move with nobody running is finished once; hand-back follows a known reset (GH-212) ---

def _cut_short_failover(sb, g, fakes, monkeypatch, rule=None):
    """A failover that died after the old pane closed and before the new agent started: handoff.md is written, no agent runs."""
    import time as _t
    configure(sb, failover={"rules": [{**RULE, **(rule or {})}]})
    limited(monkeypatch, g)
    real = g._start_switched_agent
    monkeypatch.setattr(g, "_start_switched_agent", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sweep(g, now=_t.time())
    monkeypatch.setattr(g, "_start_switched_agent", real)
    fakes.panes[:] = [p for p in fakes.panes if p["agent"] is None]   # nobody runs there
    (item,) = state(g).values()
    assert item["phase"] == "switching"
    return item


def test_a_cut_short_move_with_nobody_running_is_finished_once_from_its_handoff(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    _cut_short_failover(sb, grove_mod, fakes, monkeypatch, {"notify": True})
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    before = len([c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")])
    sweep(grove_mod, now=_t.time())
    starts = [c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]
    assert len(starts) == before + 1 and kind(starts[-1]) == "agy"
    assert "handoff.md" in starts[-1][-1]
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over" and item["owner"] == "agy"
    assert [e for e in grove_mod.failover_timeline() if e["event"] == "settled"][-1]["revived"] is True
    assert len(sent) == 1 and "restarted" in sent[0]
    # one try: the next sweep starts nothing more (the fake leaves no agy pane, so it would if it tried again)
    sweep(grove_mod, now=_t.time())
    assert len([c for c in fakes.calls if c[:3] == ("herdr", "agent", "start")]) == before + 1


def test_a_cut_short_move_is_not_finished_from_an_old_handoff_or_beside_another_agent(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    _cut_short_failover(sb, grove_mod, fakes, monkeypatch)
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: pytest.fail("must not start anything"))
    sweep(grove_mod, now=_t.time() + 2 * 3600)   # the handoff is two hours old
    assert len(sent) == 1 and "no agent running" in sent[0]
    assert state(grove_mod) == {}


def test_another_agent_running_there_is_never_started_beside(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    _cut_short_failover(sb, grove_mod, fakes, monkeypatch)
    fakes.panes.append({"pane_id": "w1:p7", "workspace_id": "w1", "tab_id": "w1:t1", "agent": "opencode", "agent_status": "idle", "cwd": str(worktree_env)})
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: pytest.fail("must not start anything"))
    sweep(grove_mod, now=_t.time())


def test_a_restart_that_fails_falls_back_to_the_notice_once(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    _cut_short_failover(sb, grove_mod, fakes, monkeypatch)
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: (_ for _ in ()).throw(grove_mod.Fail("herdr: gone")))
    sweep(grove_mod, now=_t.time())
    sweep(grove_mod, now=_t.time())
    assert len(sent) == 1 and "no agent running" in sent[0]


def test_an_unreadable_herdr_does_not_start_anything_for_a_cut_short_move(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    _cut_short_failover(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_mod, "_failover_panes", lambda item: (_ for _ in ()).throw(grove_mod.HerdrError("down", "restarting")))
    monkeypatch.setattr(grove_mod, "switch_one", lambda *a, **k: pytest.fail("must not start anything"))
    try:
        sweep(grove_mod, now=_t.time())
    except grove_mod.Fail:
        pass
    (item,) = state(grove_mod).values()
    assert item["phase"] == "switching"


def test_hand_back_follows_a_known_reset_not_the_default_window(sb, grove_mod, fakes, worktree_env, monkeypatch):
    new = failed_over(sb, grove_mod, fakes, monkeypatch, {"handBack": True})   # handBackAfter not set: 300 minutes by default
    (key,) = state(grove_mod)
    items = state(grove_mod)
    items[key]["resetsAt"] = 1000.0 + 40 * 60   # the limit resets in 40 minutes
    grove_mod.save_failover_state(items)
    assert sweep(grove_mod, now=1000.0 + 41 * 60)["handedBack"] == []         # reset passed, margin not yet
    assert sweep(grove_mod, now=1000.0 + 46 * 60)["handedBack"] == ["demo/PROJ-5-Thing"]


def test_a_handbackafter_the_user_set_still_holds_and_no_known_reset_uses_the_window(sb, grove_mod, fakes, worktree_env, monkeypatch):
    failed_over(sb, grove_mod, fakes, monkeypatch, {"handBack": True, "handBackAfter": 120})
    (key,) = state(grove_mod)
    items = state(grove_mod)
    items[key]["resetsAt"] = 1000.0 + 40 * 60
    grove_mod.save_failover_state(items)
    assert sweep(grove_mod, now=1000.0 + 60 * 60)["handedBack"] == []          # the user said 120 minutes
    assert sweep(grove_mod, now=1000.0 + 121 * 60)["handedBack"] == ["demo/PROJ-5-Thing"]


# --- a sweep whose reader is gone (a scoped sweep outliving the bridge that started it) finishes its move (GH-212) ---

@pytest.mark.parametrize("which", ["stdout", "stderr"])
def test_a_sweep_whose_output_is_closed_mid_move_still_completes_and_records_it(sb, grove_mod, fakes, worktree_env, monkeypatch, which):
    import os, sys
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    r, w = os.pipe()
    stream = os.fdopen(w, "w")
    monkeypatch.setattr(sys, which, stream)
    real = grove_mod._start_switched_agent

    def start_after_the_reader_left(*a, **k):
        os.close(r)   # the bridge exited: nobody reads the pipe any more, in the middle of the move
        return real(*a, **k)   # prints "agy started ..." into the closed pipe
    monkeypatch.setattr(grove_mod, "_start_switched_agent", start_after_the_reader_left)
    monkeypatch.setattr(grove_mod, "warn", lambda m: print(m, file=sys.stderr, flush=True))
    run_failover(grove_mod, "--json")   # no BrokenPipeError
    assert kind(started(fakes)) == "agy"
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over" and item["owner"] == "agy"
    assert [e["event"] for e in grove_mod.failover_timeline()] == ["failover"]
    assert not (grove_mod.STATE_DIR / "locks" / "failover.lock").exists()
    assert sys.stdout is stream or which == "stderr"   # the process's own streams are put back after the sweep


def test_a_restart_with_a_closed_output_is_not_taken_for_a_failed_start(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import os, sys, time as _t
    _cut_short_failover(sb, grove_mod, fakes, monkeypatch)
    sent = []
    monkeypatch.setattr(grove_mod, "failover_notify", lambda t, b: sent.append(t))
    r, w = os.pipe()
    os.close(r)
    monkeypatch.setattr(sys, "stdout", os.fdopen(w, "w"))
    run_failover(grove_mod, "--json")
    (item,) = state(grove_mod).values()
    assert item["phase"] == "failed-over" and item["owner"] == "agy" and sent == []


# --- a restart keeps the rule's model and a Desk session's folder (GH-212) ---

def test_a_cut_short_move_restarts_on_the_rules_model(sb, grove_mod, fakes, worktree_env, monkeypatch):
    import time as _t
    item = _cut_short_failover(sb, grove_mod, fakes, monkeypatch, {"model": "big-model"})
    assert item["model"] == "big-model"   # stored before the move
    seen = {}
    real = grove_mod.agent_command
    def spy(kind_, model, *a, **k):
        seen["model"] = model
        return real(kind_, model, *a, **k)
    monkeypatch.setattr(grove_mod, "agent_command", spy)
    sweep(grove_mod, now=_t.time())
    assert seen["model"] == "big-model"
    (item,) = state(grove_mod).values()
    assert item["owner"] == "agy"


def test_a_cut_short_desk_move_restarts_in_the_folder_the_session_ran_in(sb, grove_mod, fakes, monkeypatch):
    import time as _t
    elsewhere = sb.home / "projects" / "elsewhere"
    elsewhere.mkdir(parents=True)
    grove_mod.DESK_ROOT.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "ON_WINDOWS", False)
    fakes.workspaces = [{"workspace_id": "wd", "label": "desk"}]
    fakes.panes = [{"pane_id": "wd:p1", "workspace_id": "wd", "tab_id": "wd:t1", "agent": "claude", "agent_status": "idle", "cwd": str(elsewhere)},
                   {"pane_id": "wd:p2", "workspace_id": "wd", "tab_id": "wd:t1", "agent": None, "agent_status": "unknown", "cwd": str(elsewhere)}]
    configure(sb, failover={"rules": [RULE]})
    limited(monkeypatch, grove_mod)
    real = grove_mod._start_switched_agent
    monkeypatch.setattr(grove_mod, "_start_switched_agent", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        sweep(grove_mod, now=_t.time())
    monkeypatch.setattr(grove_mod, "_start_switched_agent", real)
    (item,) = state(grove_mod).values()
    assert item["folder"] == str(elsewhere)
    # the old pane is gone, and the shell pane that was beside it now sits elsewhere: only the record knows
    fakes.panes[:] = [{**p, "cwd": str(grove_mod.DESK_ROOT)} for p in fakes.panes if p["agent"] is None]
    fakes.calls.clear()
    sweep(grove_mod, now=_t.time())
    split = next(c for c in fakes.calls if c[:3] == ("herdr", "pane", "split"))
    assert split[split.index("--cwd") + 1] == str(elsewhere)
    assert kind(started(fakes)) == "agy"


# --- private files (GH-212) ---

@pytest.mark.skipif(__import__("os").name == "nt", reason="no modes on Windows")
def test_handoff_and_state_files_are_for_the_user_only_from_the_first_byte(sb, grove_mod, worktree_env, monkeypatch):
    import os, stat
    seen = []
    real_open = os.open
    def spy(path, flags, mode=0o777, **k):
        if str(path).endswith(".tmp"):
            seen.append(mode)
        return real_open(path, flags, mode, **k)
    monkeypatch.setattr(os, "open", spy)
    from test_switch import run_switch, git_dir_of
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "ok\n> ")
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "agy")
    assert 0o600 in seen
    h = git_dir_of(sb, worktree_env) / "handoff.md"
    assert stat.S_IMODE(h.stat().st_mode) == 0o600
