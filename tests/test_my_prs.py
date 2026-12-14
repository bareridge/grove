"""The author's side: my open PRs (my_prs, one GraphQL request), what changed on
them since the last read (my_pr_changes, kept in ~/.grove/my-prs.json), and
grove close, which parks a worktree waiting on review by closing its herdr
workspace. gh and herdr are faked as in test_board."""
from __future__ import annotations

import json
import time
from argparse import Namespace

import pytest

from test_board import board_world, fakes, grove_mod  # noqa: F401 (fixtures)


def mine_pr(repo: str, n: int, title: str, branch: str, *, created: str = "2026-11-20T09:00:00Z", ready: str | None = None,
            updated: str = "2026-11-21T09:00:00Z", draft: bool = False, asked: tuple[str, ...] = (),
            reviews: tuple[tuple[str, str, str], ...] = (), comments: tuple[tuple[str, str], ...] = (),
            checks: tuple[str, ...] = (), decision: str | None = None, base: str = "main") -> dict:
    """A PR as my_prs' GraphQL answer has it. reviews: (login, state, at), or (login, state, at, body, inline
    comments); comments: (login, at); checks: conclusions."""
    return {
        "id": f"PR_{repo}_{n}", "number": n, "title": title, "url": f"https://github.com/{repo}/pull/{n}", "state": "OPEN",
        "isDraft": draft, "createdAt": created, "updatedAt": updated, "headRefName": branch, "baseRefName": base,
        "reviewDecision": decision, "repository": {"nameWithOwner": repo},
        "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User", "login": a}} for a in asked]},
        "reviews": {"nodes": [{"author": {"login": r[0], "__typename": "Bot" if r[0].endswith("[bot]") else "User"}, "state": r[1],
                               "submittedAt": r[2], "body": r[3] if len(r) > 3 else "", "comments": {"totalCount": r[4] if len(r) > 4 else 0}}
                              for r in reviews]},
        "comments": {"nodes": [{"author": {"login": w, "__typename": "User"}, "createdAt": at} for w, at in comments]},
        "timelineItems": {"nodes": [{"createdAt": ready}] if ready else []},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": [
            {"__typename": "CheckRun", "name": f"c{i}", "status": "COMPLETED" if c else "IN_PROGRESS", "conclusion": c or None}
            for i, c in enumerate(checks)]}} if checks else None}}]},
    }


def gone_pr(pr: dict, state: str) -> dict:
    return {"id": pr["id"], "number": pr["number"], "title": pr["title"], "url": pr["url"], "state": state,
            "repository": pr["repository"]}


def test_my_prs_is_one_request_and_reads_each_prs_review_checks_and_waiting(grove_mod, fakes):
    fakes.mine = [
        mine_pr("acme/demo", 5, "Older", "PROJ-9-Feature", asked=("kim",), ready="2026-11-21T08:00:00Z",
                reviews=(("me", "COMMENTED", "2026-11-21T09:00:00Z"), ("lint[bot]", "COMMENTED", "2026-11-21T09:00:00Z")),
                checks=("SUCCESS", "FAILURE", "")),
        mine_pr("acme/tool", 7, "Sent back", "GH-3-Thing",
                reviews=(("kim", "CHANGES_REQUESTED", "2026-11-21T10:00:00Z"), ("kim", "COMMENTED", "2026-11-21T11:00:00Z")),
                comments=(("sam", "2026-11-21T12:00:00Z"), ("me", "2026-11-21T13:00:00Z"))),
    ]
    prs, gone, why = grove_mod.my_prs()
    assert why == "" and gone == {}
    calls = [c for c in fakes.calls if c[0] == "gh"]
    assert len(calls) == 1 and calls[0][1:3] == ("api", "graphql") and "gone:" not in calls[0][4]
    a, b = prs
    assert (a["repo"], a["number"], a["branch"], a["base"]) == ("acme/demo", 5, "PROJ-9-Feature", "main")
    assert a["reviewers"] == ["kim"] and a["ready"] == "2026-11-21T08:00:00Z" and a["created"] == "2026-11-20T09:00:00Z"
    assert (a["review"], a["others"]) == ("none yet", 0)  # my own comment and a bot's are not a review
    assert grove_mod.pr_checks(a) == (1, 1, 1) and a["failing"]
    # Changes requested stands until kim approves: a comment after it does not lift it.
    assert (b["review"], b["review_by"], b["others"], b["others_at"]) == ("changes requested", "kim", 3, "2026-11-21T12:00:00Z")
    assert b["ready"] == b["created"] and not b["failing"]
    fakes.gone = {}
    prs, gone, why = grove_mod.my_prs(["PR_gone_for_good"])  # GitHub no longer knows it: asked again without it
    assert why == "" and len(prs) == 2 and gone == {}
    grove_mod.gh_json = lambda args, cwd=None: (None, "gh not on PATH")
    assert grove_mod.my_prs() == ([], {}, "gh not on PATH")


@pytest.mark.parametrize("reviews, decision, want", [
    ((), None, ("none yet", "")),
    ((("kim", "COMMENTED"),), None, ("commented", "kim")),
    ((("kim", "APPROVED"), ("sam", "COMMENTED")), None, ("approved", "kim")),
    ((("kim", "CHANGES_REQUESTED"), ("kim", "APPROVED")), None, ("approved", "kim")),
    ((("kim", "APPROVED"), ("sam", "CHANGES_REQUESTED")), None, ("changes requested", "sam")),
    ((("kim", "CHANGES_REQUESTED"), ("kim", "DISMISSED")), None, ("none yet", "")),
    ((("kim", "APPROVED"),), "REVIEW_REQUIRED", ("approved", "kim")),  # one approval of two: still approved by kim
    ((("kim", "CHANGES_REQUESTED"), ("sam", "APPROVED")), "APPROVED", ("approved", "sam")),
])
def test_review_state(grove_mod, reviews, decision, want):
    got = grove_mod.review_state([{"who": w, "state": s, "at": f"2026-11-21T0{i}:00:00Z"} for i, (w, s) in enumerate(reviews)],
                                 decision or "")
    assert got == want


def test_my_pr_read_announces_each_change_once_and_nothing_on_the_first_read(grove_mod, fakes):
    """The first read only records. Then each transition is one change: approved,
    changes requested, new comments, checks turning failing, merged, closed
    unmerged; the same state again says nothing. A PR opened since is not news."""
    waiting = mine_pr("acme/demo", 5, "Waiting", "PROJ-9-Feature", asked=("kim",))
    other = mine_pr("acme/demo", 6, "Other", "quick-Plain", checks=("",))
    third = mine_pr("acme/tool", 7, "Third", "GH-3-Thing")

    def read(*prs, gone=()):
        fakes.mine = list(prs)
        fakes.gone = {g["id"]: g for g in gone}
        found, changes, why = grove_mod.my_pr_read()
        assert why == ""
        return [(c["pr"]["number"], c["what"], c["by"], c["n"]) for c in changes]

    assert read(waiting, other) == []  # the first read ever: recorded, nothing announced
    record = json.loads(grove_mod.MY_PRS_PATH.read_text(encoding="utf-8"))["prs"]
    assert set(record) == {waiting["id"], other["id"]} and record[waiting["id"]]["review"] == "none yet"
    assert read(waiting, other, third) == []  # opened since: I know
    assert read(waiting, other, third) == []  # nothing changed
    commented = {**waiting, "comments": {"nodes": [{"author": {"login": "kim", "__typename": "User"}, "createdAt": "2026-11-22T01:00:00Z"}]}}
    failing = mine_pr("acme/demo", 6, "Other", "quick-Plain", checks=("FAILURE",))
    assert read(commented, failing, third) == [(5, "comments", "", 1), (6, "checks failing", "", 1)]
    assert read(commented, failing, third) == []  # still failing, the same comment: said once
    sent_back = {**commented, "reviews": {"nodes": [{"author": {"login": "kim", "__typename": "User"}, "state": "CHANGES_REQUESTED",
                                                      "submittedAt": "2026-11-22T02:00:00Z"}]}}
    assert read(sent_back, failing, third) == [(5, "changes requested", "kim", 0)]  # its review comment goes with it
    approved = {**sent_back, "reviews": {"nodes": sent_back["reviews"]["nodes"] + [
        {"author": {"login": "kim", "__typename": "User"}, "state": "APPROVED", "submittedAt": "2026-11-22T03:00:00Z"}]}}
    assert read(approved, failing, third) == [(5, "approved", "kim", 0)]
    # #5 merged, #6 closed unmerged, #7 still open but no longer listed (past the first 50): kept as it was.
    assert read(gone=(gone_pr(approved, "MERGED"), gone_pr(failing, "CLOSED"), gone_pr(third, "OPEN"))) == [
        (5, "merged", "", 0), (6, "closed", "", 0)]
    assert set(json.loads(grove_mod.MY_PRS_PATH.read_text(encoding="utf-8"))["prs"]) == {third["id"]}
    assert read(third) == []
    grove_mod.MY_PRS_PATH.write_text("not json", encoding="utf-8")
    assert read(third) == []  # unreadable: starts over, as the first read
    grove_mod.gh_json = lambda args, cwd=None: (None, "gh not on PATH")
    assert grove_mod.my_pr_read() == ([], [], "gh not on PATH")


def test_an_approval_counts_what_was_said_with_it(grove_mod):
    """n of an approval or changes requested: what came with it to answer (a
    review body, inline comments, conversation comments), 0 for a bare one; a
    record from before talk was kept counts all that is new by others."""
    def shaped(*reviews, comments=()):
        return grove_mod.my_pr_shape(mine_pr("acme/demo", 5, "Waiting", "PROJ-9-Feature", reviews=reviews, comments=comments), "me")

    def changes(seen, pr):
        return [(c["what"], c["n"]) for c in grove_mod.my_pr_changes(seen, [pr], {})[0]]
    waiting = shaped(("me", "COMMENTED", "2026-11-22T00:00:00Z", "a note to self", 0))
    assert (waiting["others"], waiting["talk"]) == (0, 0)
    _, seen = grove_mod.my_pr_changes(None, [waiting], {})
    bare = shaped(("kim", "APPROVED", "2026-11-22T01:00:00Z"))
    nit = shaped(("kim", "APPROVED", "2026-11-22T01:00:00Z", "", 1), comments=(("tim", "2026-11-22T02:00:00Z"),))
    sent_back = shaped(("kim", "CHANGES_REQUESTED", "2026-11-22T01:00:00Z", "Rename it.", 3))
    assert (bare["talk"], nit["talk"], sent_back["talk"]) == (0, 2, 1)
    assert changes(seen, bare) == [("approved", 0)]
    assert changes(seen, nit) == [("approved", 2)]
    assert changes(seen, sent_back) == [("changes requested", 1)]
    old = {pid: {k: v for k, v in was.items() if k != "talk"} for pid, was in seen.items()}
    assert changes(old, bare) == [("approved", 1)] and changes(old, nit) == [("approved", 2)]


def test_branch_ticket_names_the_ticket_by_the_repos_tracker(sb, repo, grove_mod):
    sb.add_repo("tool", tracker={"type": "github", "repo": "me/tool"})
    assert grove_mod.branch_ticket("demo", "PROJ-9-Feature") == ("jira", "", "PROJ-9")
    assert grove_mod.branch_ticket("tool", "GH-3-Thing") == ("github", "me/tool", "GH-3")
    assert grove_mod.branch_ticket("elsewhere", "PROJ-10145-SkipScrub") == ("jira", "", "PROJ-10145")  # a repo not here: Jira
    assert grove_mod.branch_ticket("demo", "quick-Plain") is None


def test_grove_close_parks_the_workspace_never_a_busy_claude(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    """grove close closes the worktree's own workspace and leaves the worktree;
    it refuses outside herdr, while its claude works or waits at a prompt, and
    from a pane inside it."""
    board_world(sb, repo, fakes)
    args = Namespace(repo="demo", target="PROJ-9-Feature")
    with pytest.raises(grove_mod.Fail, match="inside herdr only"):
        grove_mod.cmd_close(args)
    monkeypatch.setenv("HERDR_ENV", "1")
    with pytest.raises(grove_mod.Fail, match="is working"):
        grove_mod.cmd_close(args)
    fakes.panes[0]["agent_status"] = "blocked"
    with pytest.raises(grove_mod.Fail, match="waiting at a prompt"):
        grove_mod.cmd_close(args)
    fakes.panes[0]["agent_status"] = "idle"
    monkeypatch.setenv("HERDR_PANE_ID", "p1")
    with pytest.raises(grove_mod.Fail, match="runs inside"):
        grove_mod.cmd_close(args)
    monkeypatch.delenv("HERDR_PANE_ID")
    grove_mod.cmd_close(args)
    assert ("herdr", "workspace", "close", "w1") in fakes.calls
    assert [w["label"] for w in fakes.workspaces] == ["scratch"]
    assert (sb.dev / "demo" / "PROJ-9-Feature").is_dir()
    grove_mod.cmd_close(args)  # nothing open: says so
    assert "nothing to close" in capsys.readouterr().out


def test_grove_done_moves_jira_tickets_only_with_a_token(grove_mod, monkeypatch):
    moved = []
    monkeypatch.setattr(grove_mod, "jira_transition", lambda k, t: moved.append((k, t)) or k != "PROJ-2")
    with pytest.raises(grove_mod.Fail, match="GitHub issue"):
        grove_mod.cmd_done(Namespace(tickets=["GH-12"]))
    with pytest.raises(grove_mod.Fail, match="not a Jira key"):
        grove_mod.cmd_done(Namespace(tickets=["quick-Thing"]))
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    with pytest.raises(grove_mod.Fail, match="No Jira token"):
        grove_mod.cmd_done(Namespace(tickets=["PROJ-1"]))
    assert moved == []
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: {"Authorization": "Basic fake"})
    grove_mod.cmd_done(Namespace(tickets=["proj-1"]))
    with pytest.raises(grove_mod.Fail, match="Not moved: PROJ-2"):
        grove_mod.cmd_done(Namespace(tickets=["PROJ-3", "PROJ-2"]))
    assert moved == [("PROJ-1", "Done"), ("PROJ-3", "Done"), ("PROJ-2", "Done")]


# --- the review nudge -------------------------------------------------------------

def test_working_days_skip_weekends(grove_mod):
    from datetime import timezone
    utc = timezone.utc
    e = grove_mod.iso_epoch
    fri, mon, wed = e("2026-11-20T12:00:00Z"), e("2026-11-23T12:00:00Z"), e("2026-11-25T12:00:00Z")
    assert grove_mod.working_days(fri, mon, utc) == 1.0  # half of Friday, none of the weekend, half of Monday
    assert grove_mod.working_days(mon, wed, utc) == 2.0
    assert grove_mod.working_days(e("2026-11-21T10:00:00Z"), e("2026-11-22T10:00:00Z"), utc) == 0.0  # Saturday to Sunday
    assert grove_mod.working_days(mon, fri, utc) == 0.0  # not after


def test_nudge_days_comes_from_config_json(grove_mod, monkeypatch):
    for value, days in ((3, 3), (0.5, 0.5), (0, 0), (False, 0), (-2, 2), ("9", 2), (True, 2), (None, 2)):
        monkeypatch.setattr(grove_mod, "config_data", lambda v=value: {"reviewNudgeDays": v} if v is not None else {})
        assert grove_mod.nudge_days() == days, value


def test_nudge_state_counts_from_ready_a_review_or_a_nudge(grove_mod):
    from datetime import timezone
    utc = timezone.utc
    now = grove_mod.iso_epoch("2026-11-25T12:00:00Z")  # a Wednesday noon
    pr = {"ready": "2026-11-20T12:00:00Z", "reviewed_at": "", "nudged": "", "reviewers": ["kim"], "review": "none yet", "isDraft": False}
    st = grove_mod.nudge_state(pr, 2, now, utc)
    assert (st["waiting_days"], st["overdue"], st["nudge_ago"], st["waiting_since"]) == (3.0, True, None, "2026-11-20T12:00:00Z")
    assert not grove_mod.nudge_state({**pr, "reviewed_at": "2026-11-24T12:00:00Z", "review": "commented"}, 2, now, utc)["overdue"]  # a review resets it
    nudged = grove_mod.nudge_state({**pr, "nudged": "2026-11-24T12:00:00Z"}, 2, now, utc)
    assert (nudged["waiting_days"], nudged["overdue"], nudged["nudge_ago"]) == (1.0, False, 1.0)  # a nudge too
    assert grove_mod.nudge_state({**pr, "nudged": "2026-11-20T12:00:00Z"}, 2, now, utc)["overdue"]  # two days past the nudge: again
    assert not grove_mod.nudge_state({**pr, "isDraft": True}, 2, now, utc)["overdue"]
    assert not grove_mod.nudge_state({**pr, "review": "approved"}, 2, now, utc)["overdue"]  # waits on me, not a reviewer
    assert not grove_mod.nudge_state(pr, 0, now, utc)["overdue"]  # off
    assert grove_mod.nudge_state(pr, 3, now, utc)["overdue"] and not grove_mod.nudge_state(pr, 3.5, now, utc)["overdue"]


def test_nudge_text_mentions_the_reviewers_and_the_wait(grove_mod):
    text = grove_mod.nudge_text({"reviewers": ["kim", "sam"], "waiting_days": 3.4})
    assert text == ("@kim @sam a gentle nudge: this PR has been waiting on review for 3 working days. "
                    "Could you take a look when you get a chance? Thanks!")
    assert "for 1 working day." in grove_mod.nudge_text({"reviewers": ["kim"], "waiting_days": 1})
    assert "for a little while." in grove_mod.nudge_text({"reviewers": ["kim"], "waiting_days": 0.4})


def test_my_pr_read_flags_waiting_too_long_once_and_keeps_the_nudges(grove_mod, fakes, monkeypatch):
    monkeypatch.setattr(grove_mod, "nudge_days", lambda: 2)
    now = time.time()
    fresh = mine_pr("acme/demo", 5, "Fresh", "PROJ-9-Feature", asked=("kim",), ready=grove_mod.epoch_iso(now - 3600))
    old = mine_pr("acme/demo", 6, "Old", "quick-Plain", ready=grove_mod.epoch_iso(now - 10 * 86400))  # no reviewer asked

    def read(*prs):
        fakes.mine = list(prs)
        found, changes, why = grove_mod.my_pr_read()
        assert why == ""
        return found, [(c["pr"]["number"], c["what"], c["by"], c["n"]) for c in changes]

    found, changes = read(fresh, old)
    assert changes == [] and [p["overdue"] for p in found] == [False, True]  # the first read: flagged, not announced
    overdue = {**fresh, "timelineItems": {"nodes": []}, "createdAt": grove_mod.epoch_iso(now - 10 * 86400)}
    found, changes = read(overdue, old)
    assert changes == [(5, "waiting too long", "kim", found[0]["waiting_days"] // 1)]
    assert read(overdue, old)[1] == []  # still waiting: said once
    grove_mod.write_my_prs(grove_mod.read_my_prs()[0], {overdue["url"]: grove_mod.epoch_iso(now - 3600), "https://gone": "2026-01-01T00:00:00Z"})
    found, changes = read(overdue, old)
    assert changes == [] and not found[0]["overdue"] and found[0]["nudge_ago"] is not None  # nudged: the clock runs again
    assert grove_mod.read_my_prs()[1] == {overdue["url"]: grove_mod.epoch_iso(now - 3600)}  # a nudge of a PR gone is forgotten
    reviewed = {**overdue, "reviews": {"nodes": [{"author": {"login": "kim", "__typename": "User"}, "state": "COMMENTED",
                                                   "submittedAt": grove_mod.epoch_iso(now - 60)}]}}
    found, changes = read(reviewed, old)
    assert changes == [(5, "comments", "", 1)] and not found[0]["overdue"]


def test_grove_nudge_posts_the_comment_and_records_it(sb, repo, grove_mod, fakes, monkeypatch, capsys):
    monkeypatch.setattr(grove_mod, "repo_slug", lambda r: "acme/demo" if r == "demo" else "")
    with pytest.raises(grove_mod.Fail, match="not a GitHub repo"):
        grove_mod.cmd_nudge(Namespace(repo="nowhere", number=5, message="hi"))
    with pytest.raises(grove_mod.Fail, match="--message"):
        grove_mod.cmd_nudge(Namespace(repo="demo", number=5, message=" "))
    # The sandbox's gh stub refuses everything but pr view: the call is made as gh pr comment, and fails as gh said.
    with pytest.raises(grove_mod.Fail, match="gh pr comment failed: gh stub"):
        grove_mod.cmd_nudge(Namespace(repo="demo", number=5, message="@kim a nudge"))
    assert (sb.bin / "gh-calls.log").read_text(encoding="utf-8").splitlines()[-1] == "pr comment 5 --repo acme/demo --body @kim a nudge"
    assert not grove_mod.MY_PRS_PATH.exists()  # nothing recorded for a comment not posted
    ran = []

    class Posted:
        returncode, stdout = 0, "https://github.com/acme/demo/pull/5#issuecomment-1\n"

    class FakeSubprocess:
        PIPE, STDOUT = 1, 2

        @staticmethod
        def run(argv, **kw):
            ran.append(argv)
            return Posted()

    monkeypatch.setattr(grove_mod, "subprocess", FakeSubprocess)
    grove_mod.cmd_nudge(Namespace(repo="acme/demo", number=5, message="@kim a nudge"))
    assert ran[0][1:] == ["pr", "comment", "5", "--repo", "acme/demo", "--body", "@kim a nudge"]
    seen, nudged = grove_mod.read_my_prs()
    assert seen == {} and list(nudged) == ["https://github.com/acme/demo/pull/5"]
    assert "posted: https://github.com/acme/demo/pull/5#issuecomment-1" in capsys.readouterr().out
