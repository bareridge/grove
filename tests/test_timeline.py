"""grove timeline: one thread per Desk or worktree across providers: manual switches and failovers together."""
from __future__ import annotations

import json

from test_accounts import configure
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_limits import fixture
from test_switch import run_switch, worktree_env  # noqa: F401 (fixture)


def timeline(g, capsys, *args):
    capsys.readouterr()
    g.cmd_timeline(g.parser().parse_args(["timeline", *args, "--json"]))
    return json.loads(capsys.readouterr().out)["timeline"]


def test_a_manual_switch_and_a_failover_make_one_thread(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "> ")
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode")
    configure(sb, failover={"rules": [{"from": "opencode", "to": "claude"}]})
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="opencode", agent_status="idle")
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("opencode"))
    assert grove_mod.failover_sweep(wait=0)["failedOver"] == ["demo/PROJ-5-Thing"]

    (thread,) = timeline(grove_mod, capsys)
    assert thread["target"] == "demo/PROJ-5-Thing"
    assert [(e["event"], e["from"], e["to"]) for e in thread["events"]] == [("switch", "claude", "opencode"), ("failover", "opencode", "claude")]
    assert thread["events"][0]["via"] == "manual"
    assert thread["owner"] == "claude" and thread["phase"] == "failed-over"
    assert timeline(grove_mod, capsys, "demo/PROJ-5-Thing") == [thread]


def test_no_switches_no_threads_and_the_text_form_says_so(sb, grove_mod, fakes, worktree_env, capsys):
    assert timeline(grove_mod, capsys) == []
    grove_mod.cmd_timeline(grove_mod.parser().parse_args(["timeline"]))
    assert "No switches recorded." in capsys.readouterr().out + capsys.readouterr().err


def test_the_log_is_kept_short(sb, grove_mod, monkeypatch):
    log = grove_mod.STATE_DIR / grove_mod.FAILOVER_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps({"at": i, "event": "switch", "target": "x"}) + "\n" for i in range(30000)), encoding="utf-8")
    grove_mod.failover_log({"event": "switch", "target": "x"})
    assert len(log.read_text().splitlines()) <= 1001


def test_a_manual_switch_after_a_failover_is_who_has_it_now(sb, grove_mod, fakes, worktree_env, monkeypatch, capsys):
    configure(sb, failover={"rules": [{"from": "claude", "to": "agy"}]})
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: fixture("claude"))
    assert grove_mod.failover_sweep(wait=0)["failedOver"] == ["demo/PROJ-5-Thing"]
    (thread,) = timeline(grove_mod, capsys)
    assert thread["owner"] == "agy" and thread["phase"] == "failed-over"
    new = next(p for p in fakes.panes if p["pane_id"] not in ("w1:p2",))
    new.update(pane_id="w1:p9", agent="agy", agent_status="idle")
    monkeypatch.setattr(grove_mod, "herdr_screen", lambda pane, lines=300: "> ")
    run_switch(grove_mod, "demo/PROJ-5-Thing", "--to", "opencode")
    (thread,) = timeline(grove_mod, capsys)
    assert [e["event"] for e in thread["events"]] == ["failover", "switch"]
    assert thread["owner"] == "opencode" and thread["phase"] == ""        # the failover's word is not the newest


def test_the_log_is_trimmed_to_exactly_its_last_1000_lines_through_a_temp_file(sb, grove_mod):
    log = grove_mod.STATE_DIR / grove_mod.FAILOVER_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps({"at": i, "event": "switch", "target": "x", "pad": "y" * 60}) + "\n" for i in range(30000)), encoding="utf-8")
    grove_mod.failover_log({"event": "switch", "target": "x"})
    lines = log.read_text().splitlines()
    assert len(lines) == 1000 and json.loads(lines[0])["at"] == 29001
    assert not list(log.parent.glob("failover-log.jsonl.*"))


def test_a_quiet_worktrees_older_moves_are_still_in_its_own_timeline(sb, grove_mod, capsys):
    log = grove_mod.STATE_DIR / grove_mod.FAILOVER_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    busy = [{"at": 100 + i, "event": "switch", "target": "demo/busy", "from": "claude", "to": "agy"} for i in range(900)]
    old = [{"at": 1, "event": "switch", "target": "demo/quiet", "from": "claude", "to": "agy"}]
    log.write_text("".join(json.dumps(e) + "\n" for e in old + busy), encoding="utf-8")
    threads = grove_mod.timeline_threads("demo/quiet")
    assert [t["target"] for t in threads] == ["demo/quiet"] and len(threads[0]["events"]) == 1


def test_who_has_it_now_follows_the_last_move_not_the_last_event(sb, grove_mod, capsys):
    """After a manual switch, a stop or a refusal on the thread is not a move: the owner stays the switch's."""
    log = grove_mod.STATE_DIR / grove_mod.FAILOVER_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    key = grove_mod.failover_key("worktree", "demo", "/x/demo/PROJ-5-Thing")
    grove_mod.save_failover_state({key: {"kind": "worktree", "repo": "demo", "path": "/x/demo/PROJ-5-Thing", "owner": "agy", "from": "claude",
                                        "to": "agy", "phase": "failed-over", "at": 1.0, "after": 300, "handBack": False}})

    def thread(events):
        log.write_text("".join(json.dumps({"target": "demo/PROJ-5-Thing", **e}) + "\n" for e in events), encoding="utf-8")
        (t,) = timeline(grove_mod, capsys)
        return t["owner"], t["phase"]

    failover = {"at": 10, "event": "failover", "from": "claude", "to": "agy"}
    manual = {"at": 20, "event": "switch", "from": "agy", "to": "opencode", "via": "manual"}
    assert thread([failover]) == ("agy", "failed-over")
    assert thread([failover, manual]) == ("opencode", "")
    for after in ({"at": 30, "event": "refused", "why": "x"}, {"at": 30, "event": "stopped", "agent": "opencode"}, {"at": 30, "event": "dropped"}):
        assert thread([failover, manual, after]) == ("opencode", "")
    # a move after the switch wins again: failover's own word
    assert thread([failover, manual, {"at": 40, "event": "failover", "from": "opencode", "to": "agy"}]) == ("agy", "failed-over")
    assert thread([failover, manual, {"at": 40, "event": "handBack", "from": "opencode", "to": "claude"}]) == ("agy", "failed-over")


# Every event grove can log, and whether it moves who has the worktree. A new event fails the last test until it is decided here.
# "state": failover's own record says who has it (it was written by the same move); "event": the event itself says; None: no move.
EVENT_OWNER = {
    "switch": "to",          # a manual switch: the agent it switched to, no phase
    "failover": "state",
    "handBack": "state",
    "settled": "state",      # an interrupted move settled from the panes: failover's state was set with it
    "abandoned": "event",    # the move did not happen or nobody is left: the event's own owner, which may be none
    "stopped": None,
    "refused": None,
    "dropped": None,
}


def owner_after(g, capsys, after):
    log = g.STATE_DIR / g.FAILOVER_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    key = g.failover_key("worktree", "demo", "/x/demo/PROJ-5-Thing")
    g.save_failover_state({key: {"kind": "worktree", "repo": "demo", "path": "/x/demo/PROJ-5-Thing", "owner": "claude", "from": "opencode",
                                "to": "claude", "phase": "failed-over", "at": 1.0, "after": 300, "handBack": False}})
    events = [{"at": 10, "event": "switch", "from": "claude", "to": "opencode", "via": "manual"}, {"at": 30, **after}]
    log.write_text("".join(json.dumps({"target": "demo/PROJ-5-Thing", **e}) + "\n" for e in events), encoding="utf-8")
    (t,) = timeline(g, capsys)
    return t["owner"], t["phase"]


import pytest as _pytest


@_pytest.mark.parametrize("event,how", sorted(EVENT_OWNER.items()))
def test_each_event_moves_the_owner_or_not_as_decided(sb, grove_mod, capsys, event, how):
    """After a manual switch to opencode, an event at the end of the thread: failover's state says claude."""
    extra = {"switch": {"from": "opencode", "to": "agy"}, "abandoned": {"owner": "claude"}, "settled": {"owner": "claude"}}.get(event, {})
    got = owner_after(grove_mod, capsys, {"event": event, **extra})
    want = {"to": ("agy", ""), "state": ("claude", "failed-over"), "event": ("claude", ""), None: ("opencode", "")}[how]
    assert got == want


def test_abandoned_with_nobody_left_names_nobody(sb, grove_mod, capsys):
    assert owner_after(grove_mod, capsys, {"event": "abandoned", "owner": None}) == ("", "")


def test_every_event_the_code_can_log_is_decided_above():
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "grove.py").read_text(encoding="utf-8")
    logged = set(re.findall(r'"event": "([A-Za-z]+)"', src))
    assert logged == set(EVENT_OWNER), f"decide who has it for: {sorted(logged ^ set(EVENT_OWNER))}"
