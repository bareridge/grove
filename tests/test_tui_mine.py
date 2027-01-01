"""grove tui's author side: the header's count of my PRs, P (the list, every
repo), a toast per change on one, c (park: grove close) and the parked state,
and a review with something to answer handed to the claude of the PR's
worktree: an open workspace's as it is, a parked one reopened first; a plain
approval, or autoAddress false, only a toast. The board's world is data
(fake_board)."""
from __future__ import annotations

import sys
import time

from conftest import CHECKOUT
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_my_prs import mine_pr
from test_tui import table_rows
from test_tui_actions import confirm, drive, herdr_env, select, typed, until  # noqa: F401 (fixture)

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402


def mine_world(sb, g, fakes, monkeypatch):
    """The board's world with PROJ-9-Feature's PR #10 open and its claude idle (in review),
    and my PRs: #10, and one in a repo not cloned here whose ticket is in Jira."""
    fake_board_world(sb, g, fakes, monkeypatch)
    monkeypatch.setattr(fakes.g, "repo_slug", lambda r: f"acme/{r}")
    fakes.pr_lists["demo"] = [{"number": 10, "title": "Feature", "state": "OPEN", "isDraft": False, "headRefName": "PROJ-9-Feature",
                               "baseRefName": "quick-Integration"}]
    fakes.panes[0]["agent_status"] = "idle"
    ten_days = fakes.g.epoch_iso(time.time() - 10 * 86400)  # at least 6 working days ago: past reviewNudgeDays
    an_hour = fakes.g.epoch_iso(time.time() - 3600)  # relative too: a fixed date drifts past the threshold
    fakes.mine = [mine_pr("acme/demo", 10, "Feature", "PROJ-9-Feature", asked=("kim",), ready=ten_days, checks=("SUCCESS",)),
                  mine_pr("acme/elsewhere", 3, "Away", "PROJ-100-Away", created=an_hour)]
    fakes.jira["PROJ-100"] = ("Awaiting Review", "Away")


def notices(fakes) -> list[tuple]:
    return [c[3:] for c in fakes.calls if c[:3] == ("herdr", "notification", "show")]


def test_p_lists_my_prs_and_a_change_on_one_is_one_toast(sb, grove_mod, fakes, herdr_env, monkeypatch):
    mine_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def look(app, pilot):
        seen["info"] = str(app.query_one("#info").render())
        seen["first"] = notices(fakes)
        await pilot.press("P")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.MyPrs), "the list")
        table = app.screen.query_one(grove_tui.DataTable)
        seen["rows"] = [[str(c) for c in table.get_row_at(i)] for i in range(table.row_count)]
        await pilot.press("enter")  # the first: demo #10, the longest waiting
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "what to do")
        seen["acts"] = [o[0] for o in app.screen.options]
        await pilot.press("escape")
        await until(pilot, lambda: app.screen is app.board_screen)

    async def approved(app, pilot):
        fakes.mine[0] = mine_pr("acme/demo", 10, "Feature", "PROJ-9-Feature", ready="2026-11-19T09:00:00Z", checks=("SUCCESS",),
                                reviews=(("kim", "APPROVED", "2026-11-22T09:00:00Z"),))
        app.board.read_remote()
        app.announce_mine()
        await until(pilot, lambda: notices(fakes), "the herdr notification")
        app.board_screen.show_info()
        seen["info_after"] = str(app.query_one("#info").render())
        app.board.read_remote()  # the same again: said once
        app.announce_mine()
        await pilot.pause(0.2)
        seen["notices"] = notices(fakes)

    ran = drive(grove_mod, [look, approved])
    assert "2 waiting on review, 1 waiting too long (P)" in seen["info"] and seen["first"] == []
    first, second = seen["rows"]
    assert first[:2] == ["demo #10", "Feature"] and first[3] == "kim" and first[4] == "none yet" and first[5] == "✓ 1/1"
    assert first[7].startswith("PROJ-9 ") and first[8] == "PROJ-9-Feature"
    assert second[0] == "elsewhere #3" and second[7] == "PROJ-100 Awaiting Review" and second[8] == "no worktree"
    assert seen["acts"] == ["go", "open", "nudge"]
    assert "1 waiting on review, 1 approved (P)" in seen["info_after"]
    assert seen["notices"] == [("PR approved: demo #10", "--body", "Feature (kim)", "--sound", "done")]
    # A plain approval has nothing to answer: its open workspace's idle claude is told nothing.
    assert typed(fakes) == [] and ran.argv == []


def test_c_parks_a_row_in_review_and_changes_requested_reopens_it(sb, grove_mod, fakes, herdr_env, monkeypatch):
    mine_world(sb, grove_mod, fakes, monkeypatch)
    delivered, seen = [], {}
    monkeypatch.setattr(grove_tui.GroveTui, "deliver",
                        lambda self, repo, folder, brief, steps, name=None: delivered.append((repo, folder, brief, name)))

    def states(app):
        return {cells[0].strip(): cells[1] for cells in table_rows(app)}

    async def park(app, pilot):
        seen["before"] = states(app)
        select(app, "quick-Plain")  # active: c says why not
        await pilot.press("c")
        await pilot.pause(0.1)
        seen["refused"] = app.screen is app.board_screen
        select(app, "PROJ-9-Feature")
        await pilot.press("c")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: app.run_blocking.argv, "grove close")
        # What grove close does, in herdr's fake: the workspace and its claude go.
        fakes.herdr("workspace", "close", "w1")
        app.board.read_herdr()
        app.show()
        seen["after"] = states(app)
        seen["order"] = [cells[0].strip() for cells in table_rows(app)]
        app.board_screen.show_info()
        seen["info"] = str(app.query_one("#info").render())

    async def sent_back(app, pilot):
        fakes.mine[0] = mine_pr("acme/demo", 10, "Feature", "PROJ-9-Feature", ready="2026-11-19T09:00:00Z",
                                reviews=(("kim", "CHANGES_REQUESTED", "2026-11-22T09:00:00Z"),))
        app.board.read_remote()
        app.announce_mine()
        await until(pilot, lambda: delivered, "the brief")

    ran = drive(grove_mod, [park, sent_back])
    assert seen["before"]["PROJ-9-Feature"].startswith("in review") and seen["refused"]
    assert "grove close demo PROJ-9-Feature" in seen["confirm"] and "The worktree stays as it is." in seen["confirm"]
    assert ran.argv[0] == ["close", "demo", "PROJ-9-Feature"]
    assert seen["after"]["PROJ-9-Feature"].startswith("parked")
    assert seen["order"].index("PROJ-9-Feature") > seen["order"].index("review-PR7")  # below the rows in review
    assert "3 parked" in seen["info"]  # and the two with no PR and no window: quick-Integration, GH-3-Thing
    assert ["open", "demo", "PROJ-9-Feature", "--no-focus"] in ran.argv
    (repo_, folder, brief, name), = delivered
    assert (repo_, folder, name) == ("demo", "PROJ-9-Feature", "demo-PROJ-9-Feature-PR10-review")
    assert "kim requested changes on my PR acme/demo #10" in brief and "gh pr view 10 --repo acme/demo --comments" in brief
    assert "reopened this workspace" in brief and "Address each point" in brief and "push nothing" in brief
    title, _, body, _, sound = next(n for n in notices(fakes) if n[0] == "Changes requested: demo #10")
    assert body.startswith("Feature (kim) · its workspace reopens") and sound == "request"


def test_an_approval_with_a_nit_goes_to_the_open_workspaces_claude_once(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """PROJ-9-Feature's workspace is open, its claude idle: kim approves with an
    inline nit, then comments again before the board announces either. One
    brief, of its own (the worktree's first brief untouched), typed into that
    claude; no grove open; a toast for each."""
    mine_world(sb, grove_mod, fakes, monkeypatch)
    first = grove_mod.STATE_DIR / "briefs" / "demo-PROJ-9-Feature.md"
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_text("# the ticket's own brief\n", encoding="utf-8")

    async def approved(app, pilot):
        nit = ("kim", "APPROVED", "2026-11-22T09:00:00Z", "", 1)
        fakes.mine[0] = mine_pr("acme/demo", 10, "Feature", "PROJ-9-Feature", checks=("SUCCESS",), reviews=(nit,))
        app.board.read_remote()
        fakes.mine[0] = mine_pr("acme/demo", 10, "Feature", "PROJ-9-Feature", checks=("SUCCESS",), reviews=(nit,),
                                comments=(("kim", "2026-11-22T10:00:00Z"),))
        app.board.read_remote()  # approved, then a comment: two changes waiting, one PR
        app.announce_mine()
        await until(pilot, lambda: typed(fakes), "the brief typed in")
        await pilot.pause(0.3)

    ran = drive(grove_mod, [approved])
    brief = grove_mod.STATE_DIR / "briefs" / "demo-PROJ-9-Feature-PR10-review.md"
    assert ran.argv == []
    assert typed(fakes) == [("p1", grove_tui.brief_prompt(brief))]
    assert first.read_text(encoding="utf-8") == "# the ticket's own brief\n"
    text = brief.read_text(encoding="utf-8")
    assert "kim approved my PR, with 1 comment to answer, on acme/demo #10" in text and "handed it to you here" in text
    assert "The PR is approved: nothing here blocks the merge. Take each optional nit or suggestion that is cheap and right" in text and "a draft reply" in text
    assert "push nothing, reply to nothing on GitHub" in text
    assert notices(fakes) == [("PR approved: demo #10", "--body", "Feature (kim) · 1 comment · its claude looks at them", "--sound", "done"),
                              ("New comments: demo #10", "--body", "1 new on: Feature", "--sound", "request")]


def test_autoaddress_false_leaves_a_review_a_toast(sb, grove_mod, fakes, herdr_env, monkeypatch):
    mine_world(sb, grove_mod, fakes, monkeypatch)
    (sb.tool / "config.json").write_text('{"autoAddress": false}', encoding="utf-8")

    async def sent_back(app, pilot):
        fakes.mine[0] = mine_pr("acme/demo", 10, "Feature", "PROJ-9-Feature",
                                reviews=(("kim", "CHANGES_REQUESTED", "2026-11-22T09:00:00Z", "Please rename it.", 2),))
        app.board.read_remote()
        app.announce_mine()
        await until(pilot, lambda: notices(fakes), "the herdr notification")
        await pilot.pause(0.3)

    ran = drive(grove_mod, [sent_back])
    assert ran.argv == [] and typed(fakes) == []
    assert notices(fakes) == [("Changes requested: demo #10", "--body", "Feature (kim) · 1 comment", "--sound", "request")]


def test_review_brief_by_kind_and_autoaddress_values(grove_mod, monkeypatch):
    pr = {"repo": "acme/demo", "number": 10, "title": "Feature", "url": "https://github.com/acme/demo/pull/10"}
    asked = grove_tui.review_brief("demo", pr, {"what": "changes requested", "by": "kim", "n": 2}, "reply", reopened=True)
    assert asked.startswith("kim requested changes on my PR acme/demo #10") and "reopened this workspace" in asked
    assert "Address each point" in asked and "push your commits and reply on GitHub" in asked
    assert "gh api repos/acme/demo/pulls/10/comments/<id>/replies" in asked and "push nothing and ask" in asked
    said = grove_tui.review_brief("demo", pr, {"what": "comments", "by": "", "n": 3})
    assert said.startswith("3 new comments on my PR acme/demo #10") and "These are comments, not a request for changes. Take each optional nit" in said
    assert "push nothing, reply to nothing" in said
    assert grove_tui.review_to_answer({"what": "approved", "n": 0}) is False
    assert grove_tui.review_to_answer({"what": "approved", "n": 1}) and grove_tui.review_to_answer({"what": "comments", "n": 1})
    assert not grove_tui.review_to_answer({"what": "checks failing", "n": 1})
    for value, mode in ((None, True), (True, True), (False, False), ("reply", "reply"), ("off", False), ("yes", True)):
        monkeypatch.setattr(grove_mod, "config_data", lambda v=value: {} if v is None else {"autoAddress": v})
        assert grove_tui.review_handoff(grove_mod) == mode, value


def test_a_merge_asks_to_move_its_ticket_to_done_worktree_or_not(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """My PRs merged: one confirmation moves their Jira tickets to Done (grove
    done), a worktree or not; one Done already is left out; nothing is removed."""
    from test_my_prs import gone_pr
    mine_world(sb, grove_mod, fakes, monkeypatch)
    fakes.mine.append(mine_pr("acme/elsewhere", 4, "Finished", "PROJ-101-Finished"))
    fakes.jira["PROJ-101"] = ("Done", "Finished")
    seen = {}

    async def merged(app, pilot):
        fakes.gone = {pr["id"]: gone_pr(pr, "MERGED") for pr in fakes.mine}
        fakes.mine = []
        app.board.read_remote()
        app.announce_mine()
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: app.run_blocking.argv, "grove done")

    ran = drive(grove_mod, [merged])
    c = seen["confirm"]
    assert "PROJ-9: demo PR #10 merged" in c and "PROJ-100: elsewhere PR #3 merged" in c and "PROJ-101" not in c
    assert "any worktree stays as it is" in c
    assert ran.argv == [["done", "PROJ-9", "PROJ-100"]]


def test_merged_tickets_by_branch_or_an_old_records_title(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)  # demo and tool known here
    pr = {"repo": "acme/demo", "number": 1, "title": "PROJ-9: a feature", "url": "u1", "branch": "PROJ-9-Feature"}
    changes = [{"pr": pr, "what": "merged"},
               {"pr": {**pr, "number": 2, "branch": "PROJ-9-Again"}, "what": "merged"},  # the same ticket: once
               {"pr": {"repo": "acme/tool", "number": 3, "title": "GH-3: x", "url": "u3", "branch": "GH-3-Thing"}, "what": "merged"},
               {"pr": {"repo": "acme/old", "number": 4, "title": "PROJ-77, PROJ-78: from before branches were kept", "url": "u4"}, "what": "merged"},
               {"pr": {**pr, "number": 5, "branch": "quick-Plain"}, "what": "merged"},
               {"pr": {**pr, "number": 6, "branch": "PROJ-50-Closed"}, "what": "closed"}]
    got = grove_tui.merged_tickets(grove_mod, {"acme/demo": "demo", "acme/tool": "tool"}, changes)
    assert [(k, p["number"]) for k, p in got] == [("PROJ-9", 1), ("PROJ-77", 4)]


def test_u_drafts_a_nudge_and_posts_only_on_confirmation(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """A PR with no review for reviewNudgeDays working days is flagged on the
    board, in P and in the header (its toast comes with the transition, not the
    first read); u drafts a reminder to edit, posted (grove nudge) only on Post
    it; a PR with no reviewer asked says so instead."""
    from test_tui_actions import write
    mine_world(sb, grove_mod, fakes, monkeypatch)  # #10: ready ten days ago, kim asked, no review: overdue
    seen = {}

    async def flagged(app, pilot):
        seen["first"] = notices(fakes)
        seen["info"] = str(app.query_one("#info").render())
        seen["board"] = {cells[0].strip(): cells[1] for cells in table_rows(app)}
        app.board_screen.query_one(grove_tui.DataTable).move_cursor(row=next(
            i for i, (k, _) in enumerate(app.shown) if k.endswith("PROJ-9-Feature")))
        await until(pilot, lambda: "working days with no review from kim" in str(app.query_one("#detail").render()), "the detail pane")
        seen["detail"] = str(app.query_one("#detail").render())

    async def nudge_from_board(app, pilot):
        await pilot.press("u")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Write), "the draft")
        seen["draft"] = app.screen.query_one(grove_tui.TextArea).text
        seen["title"] = app.screen.title_text
        await write(app, pilot, "")  # Don't post
        await pilot.pause(0.1)
        seen["after_skip"] = list(app.run_blocking.argv)
        await pilot.press("u")
        await write(app, pilot, "@kim edited by hand")
        await until(pilot, lambda: app.run_blocking.argv, "grove nudge")

    async def no_reviewer(app, pilot):
        await pilot.press("P")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.MyPrs), "the list")
        table = app.screen.query_one(grove_tui.DataTable)
        seen["list"] = [str(c) for c in table.get_row_at(0)]
        await pilot.press("down", "u")  # elsewhere #3: nobody asked
        await pilot.pause(0.2)
        seen["no_reviewer"] = app.screen is app.board_screen and not isinstance(app.screen, grove_tui.Write)

    ran = drive(grove_mod, [flagged, nudge_from_board, no_reviewer])
    assert seen["first"] == []
    assert "1 waiting too long" in seen["info"]
    assert seen["board"]["PROJ-9-Feature"].startswith("in review waiting ") and seen["board"]["PROJ-9-Feature"].endswith("d")
    assert "working days with no review from kim (u nudges)" in seen["detail"]
    assert seen["title"] == "Nudge kim on acme/demo #10"
    assert seen["draft"].startswith("@kim a gentle nudge: this PR has been waiting on review for ") and "working days" in seen["draft"]
    assert seen["after_skip"] == []
    assert ran.argv == [["nudge", "acme/demo", "10", "--message", "@kim edited by hand"]]
    assert seen["list"][0] == "demo #10" and "waiting " in seen["list"][2]
    assert seen["no_reviewer"] and len(ran.argv) == 1
