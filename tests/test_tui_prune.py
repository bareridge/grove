"""grove tui's state column, its order and count, X (prune), the MODEL column
(each claude's model and context, from its session's transcript), tree_git's
new fields (the one test here with real git), and herdr's commands that print
nothing. The board's world is data (fake_board)."""
from __future__ import annotations

import json
import os
import sys
import time

import pytest

from conftest import CHECKOUT
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui import table_rows
from test_tui_actions import confirm, drive, herdr_env, typed, until  # noqa: F401 (fixture)

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402

DAY = 86400
NOW = 1_800_000_000.0


def row(**over) -> dict:
    """A change's row as Board.rows makes it: a quick change, clean, no PR, no agent."""
    base = {"kind": "quick", "pending": False, "elsewhere": False, "agent_top": "-", "pr": None,
            "git": {"dirty": 0, "unpushed": 0, "committed": NOW - 3600, "touched": None}}
    git = {**base["git"], **over.pop("git", {})}
    return {**base, **over, "git": git}


def state(r, read=True, days=7):
    return grove_tui.row_state(r, read, days, NOW)


MERGED, OPEN, CLOSED = ({"number": 5, "state": s} for s in ("MERGED", "OPEN", "CLOSED"))


def test_each_state_from_a_rows_data():
    assert state(row(pr=MERGED)) == "done"  # merged and clean
    assert state(row(pr=MERGED, agent_top="working")) == "active"  # its claude is busy: not yet
    assert state(row(pr=MERGED, git={"dirty": 2, "touched": NOW - 60})) == "active"  # merged, edits left
    assert state(row(pr=OPEN)) == "in review"
    assert state(row(pr=OPEN, where="-", herdr_read=True)) == "parked"  # no workspace or pane open in it
    assert state(row(pr=OPEN, where="w1", herdr_read=True)) == "in review"
    assert state(row(pr=OPEN, where="-", herdr_read=False)) == "in review"  # herdr not read: not known to be closed
    assert state(row(pr=OPEN, where="-", herdr_read=True, git={"unpushed": 1})) == "active"
    assert state(row(pr={**OPEN, "isDraft": True})) == "in review"
    assert state(row(pr=OPEN, git={"unpushed": 1})) == "active"  # its PR is behind what is here
    assert state(row(git={"dirty": 1, "touched": NOW - 60})) == "active"
    assert state(row()) == "active"  # started lately, no PR yet
    assert state(row(git={"committed": NOW - 9 * DAY})) == "stale"  # no PR, nothing for 9 days
    assert state(row(git={"committed": NOW - 9 * DAY}), days=10) == "active"  # staleDays: 10
    assert state(row(git={"committed": NOW - 9 * DAY, "dirty": 1, "touched": NOW - 8 * DAY})) == "stale"  # forgotten edits
    assert state(row(git={"committed": NOW - 9 * DAY, "dirty": 1, "touched": NOW - 60})) == "active"  # edited today
    assert state(row(pr=CLOSED)) == "stale"  # closed unmerged, nothing in hand
    assert state(row(pending=True, pr=MERGED)) == "removing"
    assert state(row(pr=MERGED), read=False) == ""  # PRs not read yet: not known
    assert state(row(git={"dirty": 1}), read=False) == "active"
    assert state({**row(), "git": {}}) == ""  # git not read yet

    review = row(kind="review", git={"dirty": 0})
    assert state({**review, "pr": {"number": 7, "review": "PR merged"}}) == "reviewed"
    assert state({**review, "pr": {"number": 7, "review": "PR closed"}}) == "reviewed"
    assert state({**review, "pr": {"number": 7, "review": "PR open, approved"}}) == "in review"
    assert state({**review, "agent_top": "working", "pr": {"number": 7, "review": "PR merged"}}) == "active"
    assert state({**review, "pr": {"number": 7, "review": ""}}, read=False) == ""


def test_stale_days_comes_from_config_json(grove_mod, monkeypatch):
    for value, days in ((3, 3), (0.5, 0.5), (0, 7), (-2, 7), ("9", 7), (True, 7), (None, 7)):
        monkeypatch.setattr(grove_mod, "config_data", lambda v=value: {"staleDays": v} if v is not None else {})
        assert grove_tui.stale_days(grove_mod) == days, value

    def broken():
        raise grove_mod.Fail("config.json could not be read")
    monkeypatch.setattr(grove_mod, "config_data", broken)
    assert grove_tui.stale_days(grove_mod) == 7


# --- the board: order, dimming, count -----------------------------------------------------

def prune_world(sb, g, fakes, monkeypatch):
    """The board's world with quick-Integration and quick-Plain merged, PROJ-9-Feature's PR
    open, review-PR7's PR merged and tool's GH-3-Thing untouched for 12 days."""
    w = fake_board_world(sb, g, fakes, monkeypatch)
    w.age("tool", "GH-3-Thing", 12)
    fakes.pr_lists["demo"] = [
        {"number": 10, "title": "Feature", "state": "OPEN", "isDraft": False, "headRefName": "PROJ-9-Feature", "baseRefName": "quick-Integration"},
        {"number": 11, "title": "Plain", "state": "MERGED", "isDraft": False, "headRefName": "quick-Plain", "baseRefName": "main"},
        {"number": 12, "title": "Integration", "state": "MERGED", "isDraft": False, "headRefName": "quick-Integration", "baseRefName": "main"}]
    fakes.prs["7"]["state"] = "MERGED"
    fakes.panes[1]["agent_status"] = "idle"  # quick-Plain's claude: done is not held back by an idle one
    return w


def test_board_orders_by_state_dims_done_and_counts(sb, grove_mod, fakes, monkeypatch):
    prune_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def look(app, pilot):
        seen["rows"] = table_rows(app)
        seen["info"] = str(app.query_one("#info").render())
        table = app.query_one(grove_tui.DataTable)
        seen["dim"] = {str(cells[0]).strip(): cells[1].spans for i in range(table.row_count)
                       if not isinstance((cells := table.get_row_at(i))[1], str)}

    drive(grove_mod, [look])
    order = [(cells[0].strip(), cells[1]) for cells in seen["rows"]]
    assert order == [("▾ demo (4)", ""), ("PROJ-9-Feature", "active"),  # its claude is working
                     ("quick-Integration", "done"), ("quick-Plain", "done"), ("review-PR7", "reviewed"),
                     ("▾ tool (1)", ""), ("GH-3-Thing", "stale 12d")]
    assert any("dim" in str(s.style) for s in seen["dim"]["quick-Plain"])
    assert not any("dim" in str(s.style) for s in seen["dim"]["PROJ-9-Feature"])
    assert "2 done  ·  1 reviewed  ·  1 stale  (X prunes)" in seen["info"]


# --- X ---------------------------------------------------------------------------------------

def test_prune_removes_only_done_rows_and_skips_a_refused_one(sb, grove_mod, fakes, herdr_env, monkeypatch):
    prune_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    fakes.pr_lists["demo"][0]["state"] = "MERGED"  # PROJ-9-Feature merged too, its claude idle: done, its ticket to Done
    fakes.panes[0]["agent_status"] = "idle"
    fakes.panes.append({"pane_id": "w8:p1", "workspace_id": "w8", "tab_id": "w8:t1", "agent": "claude", "agent_status": "idle", "cwd": str(sb.dev)})
    monkeypatch.chdir(sb.dev / "demo" / "review-PR7")  # grove tui runs inside the review: refused, listed
    seen = {}

    async def go(app, pilot):
        app.run_blocking.answers[("remove", "demo", "quick-Plain")] = (1, "quick-Plain is held open by:\n  claude (pid 1)\n"
                                                                         "Close them first, or re-run with --close-holders.\n")
        await pilot.press("X")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: typed(fakes), "the launcher's brief")

    ran = drive(grove_mod, [go])
    # Only the done rows, each as x would, never --force; the stale GH-3-Thing stays.
    assert ran.argv == [["remove", "demo", "PROJ-9-Feature"], ["remove", "demo", "quick-Integration"], ["remove", "demo", "quick-Plain"]]
    c = seen["confirm"]
    assert "demo/PROJ-9-Feature: PR #10 merged; deletes branch PROJ-9-Feature; PROJ-9 to Done (by the launcher's claude)" in c
    assert "demo/review-PR7: grove tui itself runs inside it" in c and "GH-3-Thing" not in c
    (pane, text), = typed(fakes)  # one brief for the tickets that did not move
    assert pane == "w8:p1"
    assert "- PROJ-9: demo's worktree PROJ-9-Feature" in open(text[len("Read your brief at "):-len(" and follow it.")], encoding="utf-8").read()


def test_prune_with_nothing_done_asks_nothing(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await pilot.press("X")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, grove_tui.Confirm)

    assert drive(grove_mod, [go]).argv == []


# --- MODEL -------------------------------------------------------------------------------------

SID = "0b9c4c2e-3a51-4f7e-9d38-6a1b2c3d4e5f"


def reply(model, sent=(2, 90000, 1500), sidechain=False) -> dict:
    return {"type": "assistant", "isSidechain": sidechain, "message": {"model": model, "usage": {
        "input_tokens": sent[0], "cache_read_input_tokens": sent[1], "cache_creation_input_tokens": sent[2], "output_tokens": 400}}}


def switch(shown) -> dict:
    return {"type": "user", "message": {"role": "user", "content": f"<local-command-stdout>Set model to `{shown}` and saved as your default</local-command-stdout>"}}


def transcript(home, entries, sid=SID, folder="C--dev-demo-PROJ-9-Feature"):
    path = home / "projects" / folder / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


def test_model_from_the_transcript_and_blank_when_unsure(tmp_path):
    s = grove_tui.Sessions(tmp_path)
    tool_result = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "Set model to `Haiku 5.5`"}]}}
    transcript(tmp_path, [reply("claude-sonnet-5-5"), {"type": "user", "message": {"content": "hi"}}, reply("claude-opus-5-5"), tool_result])
    assert s.read(SID) == {"model": "opus-5.5", "id": "claude-opus-5-5", "context": 91502}

    transcript(tmp_path, [reply("claude-opus-5-5"), switch("Sonnet 5.5")])  # /model after its last reply
    assert s.read(SID)["model"] == "sonnet-5.5"
    transcript(tmp_path, [switch("Sonnet 5.5"), reply("claude-fable-5-1")])  # a switch before it: the reply says
    assert s.read(SID)["model"] == "fable-5.1"
    transcript(tmp_path, [reply("claude-opus-5-5"), reply("claude-haiku-5-5", sidechain=True)])  # a subagent's: not it
    assert s.read(SID)["model"] == "opus-5.5"
    transcript(tmp_path, [reply("claude-opus-5-5"), switch("Default (recommended)")])  # a name of no known shape: as said
    assert s.read(SID)["model"] == "Default (recomm…"
    transcript(tmp_path, [reply("some-other-model-x")])
    assert s.read(SID)["model"] == "some-other-model-x"[:15] + "…"

    for blank in ([reply("claude-opus-5-5"), reply("<synthetic>")], [{"type": "user", "message": {"content": "hi"}}], []):
        transcript(tmp_path, blank)
        assert s.read(SID) is None, blank
    assert s.read("not-a-session-id") is None and s.read(None) is None
    assert s.read("11111111-2222-3333-4444-555555555555") is None  # no such file


def test_model_reads_only_the_tail_and_again_only_when_it_changes(tmp_path):
    s = grove_tui.Sessions(tmp_path)
    path = transcript(tmp_path, [reply("claude-sonnet-5-5")] + [{"type": "user", "message": {"content": "x" * 1000}}] * 400)
    assert s.read(SID) is None  # its only reply is before the last TAIL bytes: not guessed
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(reply("claude-opus-5-5")) + "\n")
    assert s.read(SID)["model"] == "opus-5.5"
    stamp = s.seen[SID][0]
    assert s.read(SID)["model"] == "opus-5.5" and s.seen[SID][0] == stamp


def test_short_model_and_tokens():
    assert grove_tui.short_model("claude-opus-5-5") == "opus-5.5"
    assert grove_tui.short_model("claude-fable-5-1") == "fable-5.1"
    assert grove_tui.short_model("claude-sonnet-4-5-20250929") == "sonnet-4.5"
    assert grove_tui.short_model("claude-opus-4-20250514") == "opus-4"
    assert grove_tui.short_model("claude-opus-5-5[1m]") == "opus-5.5[1m]"
    assert [grove_tui.tokens(n) for n in (950, 91502, 999_400, 1_250_000)] == ["950", "92k", "999k", "1.2M"]


def test_board_shows_each_claudes_model(sb, grove_mod, fakes, monkeypatch, tmp_path):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    home = tmp_path / "claude-home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    transcript(home, [reply("claude-opus-5-5")])
    fakes.panes[0]["agent_session"] = {"agent": "claude", "kind": "id", "source": "herdr:claude", "value": SID}
    fakes.panes[1]["agent_session"] = {"agent": "claude", "kind": "id", "value": "22222222-2222-2222-2222-222222222222"}  # no transcript
    seen = {}

    async def look(app, pilot):
        await until(pilot, lambda: app.board.models, "the models")
        app.show()
        await pilot.pause(0.1)
        seen["rows"] = {cells[0].strip(): cells for cells in table_rows(app)}
        app.selected = next(k for k in app.row_by_key if k.endswith("PROJ-9-Feature"))
        app.board_screen.show_detail()
        seen["detail"] = str(app.query_one("#detail").render())

    drive(grove_mod, [look])
    assert seen["rows"]["PROJ-9-Feature"][3] == "opus-5.5 92k"
    assert seen["rows"]["quick-Plain"][3] == "-"  # a claude, but no transcript to read: blank, not a guess
    assert seen["rows"]["quick-Integration"][3] == "-"  # no agent
    assert "Model   claude-opus-5-5 · context 92k" in seen["detail"]


# --- grove.py: tree_git's new fields, herdr's silent commands -----------------------------------

def test_tree_git_reads_commit_time_unpushed_and_newest_change(sb, repo, grove_mod):
    sb.grove("new-quick", "demo", "Work")
    wt = sb.dev / "demo" / "quick-Work"
    st = grove_mod.tree_git("demo", wt, "quick-Work")
    assert st["unpushed"] == 0 and st["touched"] is None and abs(st["committed"] - time.time()) < 3600
    (wt / "new.txt").write_text("x", encoding="utf-8")
    sb.git("add", "new.txt", cwd=wt)
    sb.git("commit", "-q", "-m", "one", cwd=wt)
    (wt / "loose.txt").write_text("y", encoding="utf-8")
    os.utime(wt / "loose.txt", (NOW, NOW))
    st = grove_mod.tree_git("demo", wt, "quick-Work")
    assert st["unpushed"] == 1  # no upstream: ahead of main
    assert st["touched"] >= NOW
    sb.git("push", "-q", "-u", "origin", "quick-Work", cwd=wt)
    assert grove_mod.tree_git("demo", wt, "quick-Work")["unpushed"] == 0


@pytest.fixture
def silent_herdr(tmp_path, grove_mod, monkeypatch):
    """A herdr that prints nothing and exits 0, as herdr 0.9.5's send-text and
    send-keys do; it logs its arguments."""
    log = tmp_path / "herdr.log"
    if os.name == "nt":
        stub = tmp_path / "herdr.cmd"
        stub.write_text(f'@echo %* >> "{log}"\r\n@exit /b 0\r\n', encoding="utf-8")
    else:
        stub = tmp_path / "herdr"
        stub.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nexit 0\n', encoding="utf-8")
        stub.chmod(0o755)
    monkeypatch.setattr(grove_mod, "herdr_cli", lambda: str(stub))
    return log


def test_send_prompt_with_a_herdr_that_prints_nothing(grove_mod, silent_herdr):
    grove_tui.send_prompt(grove_mod, "w1:p1", "Read your brief")  # raised HerdrError before the Enter
    sent = silent_herdr.read_text(encoding="utf-8").split("\n")
    assert sent[0].strip().startswith("pane send-text w1:p1") and sent[1].strip() == "pane send-keys w1:p1 Enter"
    with pytest.raises(grove_mod.HerdrError, match="unexpected output"):
        grove_mod.herdr("workspace", "list")  # a read that answers nothing failed
