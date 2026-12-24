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
