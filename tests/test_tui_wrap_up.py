"""A merged PR's ticket and worktree in grove tui: doneOnMerge (ask, auto, off),
what keeps a ticket from moving on its own (Board.ticket_doubts), the record of
tickets not moved yet, and X, the wrap-up screen. The board's world is data
(fake_board); grove's runs are recorded, and Lands plays what they do in Jira."""
from __future__ import annotations

import json
import sys

from conftest import CHECKOUT
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_my_prs import gone_pr, mine_pr
from test_tui import table_rows
from test_tui_actions import confirm, drive, herdr_env, select, typed, until  # noqa: F401 (fixture)
from test_tui_prune import prune_world

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402

PROJ9 = ("jira", "", "PROJ-9")


def done_on_merge(sb, value) -> None:
    (sb.tool / "config.json").write_text(json.dumps({"doneOnMerge": value}), encoding="utf-8")


def lands(app, fakes, stuck=()) -> None:
    """grove done and grove remove move their ticket in the fake Jira too, but for those stuck."""
    ran = app.run_blocking

    def run(argv, title):
        code, out = ran(argv, title)
        args = ran.argv[-1]
        if code == 0 and args[0] in ("done", "remove"):
            key = "-".join(args[-1].split("-")[:2])
            if key in fakes.jira and key not in stuck:
                fakes.jira[key] = ("Done", fakes.jira[key][1])
        return code, out
    app.run_blocking = run


def merged_world(sb, g, fakes, monkeypatch):
    """PROJ-9-Feature's PR #10 open and mine, its claude idle, and my PR of PROJ-100 in a repo not cloned here."""
    w = fake_board_world(sb, g, fakes, monkeypatch)
    monkeypatch.setattr(g, "repo_slug", lambda r: f"acme/{r}")
    fakes.pr_lists["demo"] = [{"number": 10, "title": "PROJ-9: Feature", "state": "OPEN", "isDraft": False, "headRefName": "PROJ-9-Feature",
                               "headRefOid": "0123abc" + "0" * 33, "baseRefName": "main"}]
    fakes.panes[0]["agent_status"] = "idle"
    fakes.mine = [mine_pr("acme/demo", 10, "PROJ-9: Feature", "PROJ-9-Feature"), mine_pr("acme/elsewhere", 3, "PROJ-100: Away", "PROJ-100-Away")]
    fakes.jira["PROJ-100"] = ("In Review", "Away")
    return w


def merge(app, fakes, *numbers) -> None:
    """These PRs of mine merge on GitHub, and the board reads it."""
    for pr in [p for p in fakes.mine if p["number"] in numbers]:
        fakes.gone[pr["id"]] = gone_pr(pr, "MERGED")
        fakes.mine.remove(pr)
    for pr in fakes.pr_lists["demo"]:
        if pr["number"] in numbers:
            pr["state"] = "MERGED"
    app.board.read_remote()
    app.show()
    app.announce_mine()


def log(app) -> str:
    return "\n".join(line.text for line in app.board_screen.query_one("#log").lines)


async def wrap_screen(app, pilot) -> dict[str, tuple[str, str]]:
    """X's rows: {name: (box, what happens)}."""
    await pilot.press("X")
    await until(pilot, lambda: isinstance(app.screen, grove_tui.WrapUp) and app.screen.query("#wrap"), "the wrap-up screen")
    await pilot.pause(0.1)
    table = app.screen.query_one("#wrap")
    cells = [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]
    return {c[1]: (c[0], c[3]) for c in cells}


# --- the setting -------------------------------------------------------------------------

def test_done_on_merge_values(grove_mod, monkeypatch):
    for value, mode in ((None, "ask"), ("ask", "ask"), ("auto", "auto"), (" Auto ", "auto"), ("off", "off"), (False, "off"),
                        (True, "ask"), ("always", "ask"), (3, "ask")):
        monkeypatch.setattr(grove_mod, "config_data", lambda v=value: {} if v is None else {"doneOnMerge": v})
        assert grove_tui.done_on_merge(grove_mod) == mode, value


# --- auto --------------------------------------------------------------------------------

def test_auto_moves_every_plain_merge_without_a_dialog(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """Ten merges, in as many reads, one with a worktree here: ten tickets Done, no dialog."""
    merged_world(sb, grove_mod, fakes, monkeypatch)
    done_on_merge(sb, "auto")
    for n in range(101, 109):
        fakes.mine.append(mine_pr("acme/elsewhere", n, f"PROJ-{n}: more", f"PROJ-{n}-More"))
        fakes.jira[f"PROJ-{n}"] = ("In Review", "more")
    fakes.naming = [{"repo": "acme/demo", "number": 10, "title": "PROJ-9: Feature"}]  # the search lags: it still has the one that merged
    numbers = [10, 3, *range(101, 109)]
    keys = ["PROJ-9", "PROJ-100", *(f"PROJ-{n}" for n in range(101, 109))]
    seen = {"screens": set()}

    async def go(app, pilot):
        lands(app, fakes)
        for n in numbers:
            merge(app, fakes, n)
            await pilot.pause(0.05)
            seen["screens"].add(type(app.screen).__name__)
        await until(pilot, lambda: all(fakes.jira[k][0] == "Done" for k in keys), "every ticket Done")
        await until(pilot, lambda: not app.board.unmoved, "the record empty")
        await pilot.pause(0.1)
        seen["screens"].add(type(app.screen).__name__)
        seen["log"] = log(app)

    ran = drive(grove_mod, [go])
    assert sorted(ran.argv) == sorted(["done", k] for k in keys)
    assert seen["screens"] == {"BoardScreen"}
    assert all(f"{k} → Done" in seen["log"] for k in keys)


def test_auto_leaves_a_doubtful_ticket_and_marks_it(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """PROJ-9 has a follow-up draft of mine, PROJ-100 a teammate's open PR that only GitHub's search knows: neither
    moves; the board says so, and X lists both unticked with the reason."""
    merged_world(sb, grove_mod, fakes, monkeypatch)
    done_on_merge(sb, "auto")
    fakes.mine.append(mine_pr("acme/demo", 14, "More", "PROJ-9-More", draft=True))
    fakes.naming = [{"repo": "acme/api", "number": 8, "title": "PROJ-100: the API side"},
                    {"repo": "acme/api", "number": 9, "title": "PROJ-1001: another ticket"}]
    seen = {}

    async def go(app, pilot):
        merge(app, fakes, 10, 3)
        await until(pilot, lambda: "PROJ-100 waits" in log(app), "the log")
        app.show()
        seen["log"] = log(app)
        seen["board"] = {c[0].strip(): c[1] for c in table_rows(app)}
        seen["info"] = str(app.query_one("#info").render())
        select(app, "PROJ-9-Feature")
        await pilot.pause(0.1)
        seen["detail"] = str(app.query_one("#detail").render())
        seen["rows"] = await wrap_screen(app, pilot)

    ran = drive(grove_mod, [go])
    assert ran.argv == []
    assert "PROJ-9 waits for you (X): another PR of it is open: demo #14 (draft)" in seen["log"]
    assert "PROJ-100 waits for you (X): another PR of it is open: api #8" in seen["log"] and "#9" not in seen["log"]
    assert seen["board"]["PROJ-9-Feature"] == "done to decide" and "2 to decide  (X wraps up)" in seen["info"]
    assert "PROJ-9 was not moved to Done: another PR of it is open: demo #14 (draft)" in seen["detail"]
    assert seen["rows"]["demo/PROJ-9-Feature"][0] == "[ ]" and seen["rows"]["PROJ-100"][0] == "[ ]"
    assert "another PR of it is open: api #8" in seen["rows"]["PROJ-100"][1]


def test_a_ticket_waits_while_github_cannot_say(sb, grove_mod, fakes, monkeypatch):
    merged_world(sb, grove_mod, fakes, monkeypatch)
    done_on_merge(sb, "auto")
    fakes.naming_why = "rate limited"

    async def go(app, pilot):
        merge(app, fakes, 10)
        await until(pilot, lambda: "PROJ-9 waits" in log(app), "the log")
        assert "GitHub did not say whether another PR of it is open (rate limited)" in log(app)

    assert drive(grove_mod, [go]).argv == []


def test_auto_without_a_token_hands_the_plain_ones_to_the_launcher(sb, grove_mod, fakes, herdr_env, monkeypatch):
    merged_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    done_on_merge(sb, "auto")
    fakes.naming = [{"repo": "acme/api", "number": 8, "title": "PROJ-100: the API side"}]
    fakes.panes.append({"pane_id": "w8:p1", "workspace_id": "w8", "tab_id": "w8:t1", "agent": "claude", "agent_status": "idle", "cwd": str(sb.dev)})

    async def go(app, pilot):
        merge(app, fakes, 10, 3)
        await until(pilot, lambda: typed(fakes), "the launcher's brief")
        assert app.screen is app.board_screen
        assert list(app.board.unmoved) == ["PROJ-100"]

    assert drive(grove_mod, [go]).argv == []
    (pane, text), = typed(fakes)
    brief = open(text[len("Read your brief at "):-len(" and follow it.")], encoding="utf-8").read()
    assert pane == "w8:p1" and "- PROJ-9: acme/demo PR #10 merged" in brief and "PROJ-100" not in brief


# --- what speaks against it ---------------------------------------------------------------

def test_ticket_doubts(sb, grove_mod, fakes, monkeypatch):
    w = merged_world(sb, grove_mod, fakes, monkeypatch)
    fakes.pr_lists["demo"][0]["state"] = "MERGED"
    fakes.mine = []
    path = sb.dev / "demo" / "PROJ-9-Feature"

    def doubts(**git) -> list[str]:
        w.git[path].update({"dirty": 0, "unpushed": 0, "sha": "0123abc", **git})
        b = grove_tui.Board(grove_mod, None)
        b.read_trees()
        b.read_git()
        b.read_remote()
        return b.ticket_doubts(PROJ9)

    assert doubts() == []
    assert doubts(dirty=2) == ["PROJ-9-Feature has 2 uncommitted files"]
    # Squash-merged and its branch deleted: git counts every commit of it as unpushed, but its last one is what merged.
    assert doubts(unpushed=3) == []
    assert doubts(unpushed=1, sha="fedc987") == ["PROJ-9-Feature has a last commit that is not the one PR #10 merged (not pushed?)"]
    w.tree("demo", "PROJ-9-Again")  # work on the same ticket, no PR yet
    assert doubts() == ["its worktree PROJ-9-Again has not merged"]
    fakes.pr_lists["demo"].append({"number": 15, "title": "Again", "state": "OPEN", "isDraft": False, "headRefName": "PROJ-9-Again", "baseRefName": "main"})
    assert doubts() == ["another PR of it is open: demo #15"]


# --- off, and the record ------------------------------------------------------------------

def test_off_does_nothing_until_x_and_a_restart_remembers(sb, grove_mod, fakes, monkeypatch):
    """off: no dialog, nothing moved. A ticket with no worktree here is still X's after a restart, and leaves the
    record once someone moved it in Jira."""
    merged_world(sb, grove_mod, fakes, monkeypatch)
    done_on_merge(sb, "off")
    seen = {}

    async def merges(app, pilot):
        merge(app, fakes, 3)
        await pilot.pause(0.2)
        assert app.screen is app.board_screen

    async def later(app, pilot):
        seen["rows"] = await wrap_screen(app, pilot)
        await pilot.press("escape")
        fakes.jira["PROJ-100"] = ("Done", "Away")
        app.board.read_remote()
        assert app.board.unmoved == {}

    assert drive(grove_mod, [merges]).argv == []
    assert drive(grove_mod, [later]).argv == []
    assert seen["rows"] == {"PROJ-100": ("[x]", "PROJ-100 → Done")}
    assert json.loads((grove_mod.STATE_DIR / grove_tui.UNMOVED_FILE).read_text(encoding="utf-8")) == {"format": 1, "tickets": {}}


def test_ask_declined_is_listed_by_x(sb, grove_mod, fakes, herdr_env, monkeypatch):
    merged_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        merge(app, fakes, 3)
        await confirm(app, pilot, yes=False)
        assert "PROJ-100" in await wrap_screen(app, pilot)

    assert drive(grove_mod, [go]).argv == []


# --- X --------------------------------------------------------------------------------------

def test_x_lists_everything_finished_and_one_enter_does_the_ticked(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """Two merged changes and a finished review ticked, each removed as x would, never --force; a dirty one stays
    unticked; one held open is reported; GH-3-Thing, stale, is not listed."""
    w = prune_world(sb, grove_mod, fakes, monkeypatch)
    fakes.pr_lists["demo"][0]["state"] = "MERGED"
    fakes.panes[0]["agent_status"] = "idle"
    w.git[sb.dev / "demo" / "quick-Integration"]["dirty"] = 1
    seen = {}

    async def go(app, pilot):
        app.run_blocking.answers[("remove", "demo", "quick-Plain")] = (1, "held open by:\n  claude (pid 1)\nre-run with --close-holders.\n")
        lands(app, fakes)
        seen["rows"] = await wrap_screen(app, pilot)
        seen["title"] = str(app.screen.query_one(".title").render())
        await pilot.press("enter")
        await until(pilot, lambda: "quick-Plain:" in log(app), "the report")
        seen["log"] = log(app)

    ran = drive(grove_mod, [go])
    rows = seen["rows"]
    assert rows["demo/PROJ-9-Feature"] == ("[x]", "PROJ-9 → Done, workspace closed, worktree and branch removed, main pulled")
    assert rows["demo/review-PR7"] == ("[x]", "worktree removed")
    assert rows["demo/quick-Integration"] == (" - ", "quick-Integration has 1 uncommitted file")  # nothing X can do for it
    assert len(rows) == 4 and "3 of 4 ticked" in seen["title"]
    assert sorted(ran.argv) == [["remove", "demo", "PROJ-9-Feature"], ["remove", "demo", "quick-Plain"], ["remove", "demo", "review-PR7"]]
    assert "✓ demo/PROJ-9-Feature: removed; PROJ-9 → Done" in seen["log"] and "✓ demo/review-PR7: removed" in seen["log"]
    assert "✗ demo/quick-Plain: not removed: held open, x it alone to close what holds it" in seen["log"]


def test_space_ticks_and_a_dirty_worktree_is_never_removed(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """Ticked by hand, a dirty worktree's ticket moves (grove done) and the worktree stays; unticked, a plain row is
    left alone; nothing ticked, Enter does nothing."""
    w = merged_world(sb, grove_mod, fakes, monkeypatch)
    done_on_merge(sb, "off")
    w.git[sb.dev / "demo" / "PROJ-9-Feature"]["dirty"] = 2

    async def go(app, pilot):
        lands(app, fakes)
        merge(app, fakes, 10, 3)
        rows = await wrap_screen(app, pilot)
        assert rows["demo/PROJ-9-Feature"] == ("[ ]", "PROJ-9-Feature has 2 uncommitted files  ·  if ticked: PROJ-9 → Done, the worktree stays")
        assert rows["PROJ-100"][0] == "[x]"
        await pilot.press("down", "space", "enter")  # PROJ-100 off: nothing ticked
        await pilot.pause(0.1)
        assert isinstance(app.screen, grove_tui.WrapUp)
        await pilot.press("up", "space", "enter")
        await until(pilot, lambda: "✓ demo/PROJ-9-Feature: PROJ-9 → Done" in log(app), "the report")

    assert drive(grove_mod, [go]).argv == [["done", "PROJ-9"]]


def test_a_ticket_jira_would_not_move_is_reported_and_kept(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """grove remove exits 0 when Jira refuses the move: the report says so, and X still has the ticket."""
    merged_world(sb, grove_mod, fakes, monkeypatch)
    fakes.pr_lists["demo"][0]["state"] = "MERGED"
    fakes.mine = []

    async def go(app, pilot):
        lands(app, fakes, stuck=("PROJ-9",))
        await wrap_screen(app, pilot)
        await pilot.press("enter")
        await until(pilot, lambda: "PROJ-9 did not move to Done: it is In Progress" in log(app), "the report")
        assert "✗ demo/PROJ-9-Feature: removed; PROJ-9 did not move" in log(app)
        assert app.board.unmoved["PROJ-9"]["repo"] == "acme/demo"

    assert drive(grove_mod, [go]).argv == [["remove", "demo", "PROJ-9-Feature"]]


def test_x_without_a_token_is_one_brief_and_skips_where_it_runs(sb, grove_mod, fakes, herdr_env, monkeypatch):
    prune_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    fakes.pr_lists["demo"][0]["state"] = "MERGED"
    fakes.panes[0]["agent_status"] = "idle"
    fakes.panes.append({"pane_id": "w8:p1", "workspace_id": "w8", "tab_id": "w8:t1", "agent": "claude", "agent_status": "idle", "cwd": str(sb.dev)})
    monkeypatch.chdir(sb.dev / "demo" / "review-PR7")

    async def go(app, pilot):
        rows = await wrap_screen(app, pilot)
        assert rows["demo/review-PR7"][0] == " - " and "grove tui itself runs inside it" in rows["demo/review-PR7"][1]
        assert rows["demo/PROJ-9-Feature"][1].startswith("PROJ-9 → Done (by the launcher's claude)")
        await pilot.press("enter")
        await until(pilot, lambda: typed(fakes), "the launcher's brief")

    ran = drive(grove_mod, [go])
    assert [a[2] for a in ran.argv] == ["PROJ-9-Feature", "quick-Integration", "quick-Plain"]
    (_, text), = typed(fakes)
    assert "- PROJ-9: demo PR #10 merged" in open(text[len("Read your brief at "):-len(" and follow it.")], encoding="utf-8").read()


def test_x_alone_says_what_speaks_against_it(sb, grove_mod, fakes, herdr_env, monkeypatch):
    merged_world(sb, grove_mod, fakes, monkeypatch)
    fakes.pr_lists["demo"][0]["state"] = "MERGED"
    fakes.mine = [mine_pr("acme/demo", 14, "More", "PROJ-9-More")]

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")
        await pilot.press("x")
        assert "! another PR of it is open: demo #14" in await confirm(app, pilot, yes=False)

    assert drive(grove_mod, [go]).argv == []


def test_x_with_nothing_finished_opens_nothing(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await pilot.press("X")
        await pilot.pause(0.2)
        assert app.screen is app.board_screen

    assert drive(grove_mod, [go]).argv == []
