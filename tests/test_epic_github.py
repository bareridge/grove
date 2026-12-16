"""Epics in a GitHub-tracked repo: an epic is an issue (GH-1) whose steps are
other issues of the repo, listed in its task list and/or as its sub-issues; the
integration branch's issue is the branch ticket. Everything else is as for
Jira (test_epic.py): the same plan, the same verbs, the same --json.

gh is faked in-process (Issues, on test_epic's GH): the issues, their bodies,
the sub-issues, the PRs. Nothing leaves the sandbox.
"""
from __future__ import annotations

import json
import re

import pytest

from test_epic import GH, TRAILER, gh_pr, grove_mod, run  # noqa: F401  (grove_mod is a fixture)

SLUG = "o/demo"
EPIC_BODY = """The rest of the app, as steps.

- [ ] #2 The module
- [ ] #3 Push notices
- [ ] https://github.com/o/demo/issues/4 Sessions
- [x] #5 Chat
- [ ] https://github.com/other/repo/issues/7 Not ours
- [ ] #6 Settings

Mentions of #9 outside a task list are no step.
"""


class Issues(GH):
    """A scripted gh for issues: view, list, create, edit, close, the
    sub-issue endpoints, on top of GH's pull requests."""

    def __init__(self, g, monkeypatch):
        super().__init__(g, monkeypatch)
        self.issues: dict[int, dict] = {}
        self.subs: dict[int, list[int]] = {}
        self.next = 40
        self.closed: list[tuple[int, str]] = []
        self.sub_posts: list[tuple[int, int]] = []
        monkeypatch.setattr(g, "gh_issue", self.view)
        monkeypatch.setattr(g, "gh_exe", lambda: "gh")

    def add(self, n, title, state="OPEN", reason="", body="", labels=()):
        self.issues[n] = {"number": n, "title": title, "state": state, "stateReason": reason, "body": body,
                          "labels": [{"name": x} for x in labels]}

    def view(self, slug, key):
        i = self.issues.get(int(key.split("-")[1]))
        return ({"number": i["number"], "title": i["title"], "state": i["state"],
                 "url": f"https://github.com/{slug}/issues/{i['number']}"}, "") if i else (None, "not found")

    def json(self, args, cwd=None):
        if args[:2] == ["issue", "view"]:
            i = self.issues.get(int(args[2]))
            return (i, "") if i else (None, "not found")
        if args[:2] == ["issue", "list"]:
            return [{k: v for k, v in i.items() if k != "body"} for i in self.issues.values()], ""
        if args[0] == "api":
            if m := re.match(rf"repos/{SLUG}/issues/(\d+)/sub_issues", args[1]):
                return [{"number": n} if isinstance(n, int) else {"number": n[1], "repository_url": f"https://api.github.com/repos/{n[0]}"}
                        for n in self.subs.get(int(m.group(1)), [])], ""
            if m := re.match(rf"repos/{SLUG}/issues/(\d+)$", args[1]):
                return {"id": 1000 + int(m.group(1)), "number": int(m.group(1))}, ""
        return super().json(args, cwd)

    def run(self, args, cwd=None, input=None):
        if args[:2] == ["issue", "create"]:
            n, self.next = self.next, self.next + 1
            title = args[args.index("--title") + 1]
            labels = [args[i + 1] for i, x in enumerate(args) if x == "--label"]
            self.add(n, title, body=input, labels=labels)
            self.ran.append(list(args))
            self.issues[n]["assignee"] = args[args.index("--assignee") + 1]
            return 0, f"https://github.com/{SLUG}/issues/{n}\n"
        if args[:2] == ["issue", "edit"]:
            self.ran.append(list(args))
            self.issues[int(args[2])]["body"] = input
            return 0, ""
        if args[:2] == ["issue", "close"]:
            self.ran.append(list(args))
            self.issues[int(args[2])]["state"] = "CLOSED"
            self.issues[int(args[2])]["stateReason"] = "COMPLETED"
            self.closed.append((int(args[2]), args[args.index("--reason") + 1]))
            return 0, ""
        if args[0] == "api" and "-X" in args:
            self.ran.append(list(args))
            epic = int(re.search(r"issues/(\d+)/sub_issues", args[3]).group(1))
            sid = int(args[args.index("-F") + 1].split("=")[1]) - 1000
            self.subs.setdefault(epic, []).append(sid)
            self.sub_posts.append((epic, sid))
            return 0, ""
        return super().run(args, cwd, input)


@pytest.fixture
def ghrepo(sb):
    return sb.add_repo("demo", tracker={"type": "github", "repo": SLUG})


@pytest.fixture
def gh(grove_mod, monkeypatch):
    world = Issues(grove_mod, monkeypatch)
    world.add(1, "The Android app", body=EPIC_BODY)
    world.add(2, "The module")
    world.add(3, "Push notices")
    world.add(4, "Sessions and the live terminal")
    world.add(5, "Chat", state="CLOSED", reason="COMPLETED")
    world.add(6, "Settings", state="CLOSED", reason="NOT_PLANNED")
    world.add(9, "Unrelated")
    return world


@pytest.fixture
def issues(gh):
    return gh


def integration(sb, grove_mod, capsys, key="GH-2", short="Branch", epic="GH-1"):
    """The branch ticket's worktree, recorded as the epic's integration branch, one commit, pushed."""
    out = run(grove_mod, capsys, "new-ticket", "demo", key, short, "--epic", epic)
    wt = sb.dev / "demo" / f"{key}-{short}"
    sha = sb.commit(wt, {"integration.txt": "x\n"}, "integration")
    sb.git("push", "-q", "-u", "origin", f"{key}-{short}", cwd=wt)
    return out, wt, sha


def test_the_epic_reads_its_task_list_and_sub_issues(grove_mod, ghrepo, issues):
    info, why = grove_mod.github_epic(SLUG, "GH-1")
    assert why == "" and (info["key"], info["summary"], info["status"], info["type"]) == ("GH-1", "The Android app", "Open", "Epic")
    # The task list's issues of this repo, in its order; a URL of another repo and a mention are no steps.
    assert [(c["key"], c["status"]) for c in info["children"]] == [
        ("GH-2", "Open"), ("GH-3", "Open"), ("GH-4", "Open"), ("GH-5", "Done"), ("GH-6", "Declined")]
    assert info["children"][1]["summary"] == "Push notices" and info["children"][1]["blocked_by"] == []
    assert info["sub_issues"] is False
    # Sub-issues come first, in GitHub's order; the task list adds what they do not name.
    issues.subs[1] = [4, 3]
    info, _ = grove_mod.github_epic(SLUG, "GH-1")
    assert [c["key"] for c in info["children"]] == ["GH-4", "GH-3", "GH-2", "GH-5", "GH-6"] and info["sub_issues"] is True
    issues.issues.pop(1)
    assert grove_mod.github_epic(SLUG, "GH-1") == (None, "not found")


def test_epic_key_forms(grove_mod):
    gh = {"type": "github", "repo": SLUG}
    assert [grove_mod.epic_key(gh, x) for x in ("GH-33", "#33", "33")] == ["GH-33"] * 3
    assert grove_mod.epic_key(None, "#33") == "GH-33" and grove_mod.epic_key(None, "PROJ-1") == "PROJ-1"
    assert grove_mod.epic_key({"type": "jira", "project": "PROJ"}, "PROJ-1") == "PROJ-1"
    for tracker, raw in ((gh, "PROJ-1"), (gh, "GH-x"), ({"type": "jira", "project": "PROJ"}, "epic1")):
        with pytest.raises(grove_mod.Fail, match="Invalid epic"):
            grove_mod.epic_key(tracker, raw)
    with pytest.raises(grove_mod.Fail, match="Epics are Jira's or GitHub's"):
        grove_mod.epic_key({"type": "other"}, "GH-1")


def test_new_ticket_epic_links_and_a_step_is_cut_from_the_branch(sb, ghrepo, grove_mod, issues, capsys):
    out, wt, sha = integration(sb, grove_mod, capsys)
    assert "-b GH-2-Branch main\n" in out
    assert "GH-2-Branch is GH-1's integration branch (branch.GH-2-Branch.grove-epic)" in out
    assert sb.git("config", "--get", "branch.GH-2-Branch.grove-epic", cwd=sb.dev / "demo" / "main") == "GH-1"
    # A listed step is cut from the branch without --base; one the epic does not list, from main.
    out = run(grove_mod, capsys, "new-ticket", "demo", "GH-3", "Push")
    assert "-b GH-3-Push origin/GH-2-Branch   (base GH-2-Branch, from epic GH-1)" in out
    assert sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "GH-3-Push") == sha
    out = run(grove_mod, capsys, "new-ticket", "demo", "GH-9", "Other")
    assert "-b GH-9-Other main\n" in out and "from epic" not in out
    # An explicit --base wins; gh down is said, and refuses rather than guess.
    assert "-b GH-4-Explicit main\n" in run(grove_mod, capsys, "new-ticket", "demo", "GH-4", "Explicit", "--base", "main")
    issues.add(8, "More")
    issues.issues.pop(1)
    out = run(grove_mod, capsys, "new-ticket", "demo", "GH-8", "More", ok=False)
    assert "Cannot read GH-1 in o/demo (not found)" in out and "--base <branch>" in out
    assert not (sb.dev / "demo" / "GH-8-More").exists()
    # --epic names a GitHub epic as GH-n, #n or n; one branch per epic.
    assert "integration branch in demo is already GH-2-Branch" in run(
        grove_mod, capsys, "new-ticket", "demo", "GH-4", "Second", "--epic", "#1", ok=False)


def test_the_plan_is_the_same_shape_for_github(sb, ghrepo, grove_mod, issues, gh, capsys, monkeypatch):
    out, wt, _ = integration(sb, grove_mod, capsys)
    run(grove_mod, capsys, "new-ticket", "demo", "GH-3", "Push")
    issues.heads = {"GH-2-Branch": gh_pr(10, "GH-2-Branch", "main", draft=True), "GH-3-Push": gh_pr(12, "GH-3-Push", "GH-2-Branch")}
    text = run(grove_mod, capsys, "epic", "GH-1")
    lines = text.splitlines()
    assert lines[0] == "GH-1  The Android app  (Open)"
    assert lines[1] == "integration branch  GH-2-Branch (demo): 1 ahead of main, 0 behind (origin/main as last fetched)"
    assert lines[2].startswith("integration PR      #10 draft -> main")
    rows = {ln.split()[0]: ln for ln in lines if ln.startswith("GH-")}
    assert "GH-2 *" in text and "#10 draft" in rows["GH-2"] and "GH-2-Branch" in rows["GH-2"]
    assert "GH-3-Push" in rows["GH-3"] and "#12 open" in rows["GH-3"]
    assert "Done" in rows["GH-5"] and "Declined" in rows["GH-6"] and "Open" in rows["GH-4"]
    assert "2 of 4 steps done; open: GH-3, GH-4 + GH-2 (the branch)" in text   # Declined counts as closed
    # The checkout the epic runs in names it: the branch's own, a step's.
    assert run(grove_mod, capsys, "epic", cwd=wt).splitlines()[0] == "GH-1  The Android app  (Open)"
    assert run(grove_mod, capsys, "epic", cwd=sb.dev / "demo" / "GH-3-Push").splitlines()[0] == "GH-1  The Android app  (Open)"
    assert run(grove_mod, capsys, "epic", "#1").splitlines()[0] == "GH-1  The Android app  (Open)"

    plan = json.loads(run(grove_mod, capsys, "epic", "GH-1", "--json"))
    assert list(plan)[0] == "grove" and plan["grove"]["contracts"]["epic"] == 1
    assert plan["grove"]["features"]["epics"] == {"available": True, "why": ""}
    assert (plan["epic"], plan["tracker"], plan["tracker_repo"], plan["jira"]) == ("GH-1", "github", SLUG, True)
    assert (plan["branch"], plan["branch_key"], plan["steps"], plan["done"]) == ("GH-2-Branch", "GH-2", 4, 2)
    # The Jira plan's fields, all still there (and tracker, tracker_repo, pr_remote new; repos, each repo's branch, new with GH-40).
    assert set(plan) - {"grove"} == {
        "epic", "summary", "status", "jira", "jira_why", "tracker", "tracker_repo", "repo", "branch", "branch_key", "branch_folder",
        "ahead", "behind", "pr_remote", "pr", "pr_why", "rows", "steps", "done", "open", "branch_open", "warnings", "herdr_why", "repos"}
    assert [(r["repo"], r["branch"], r["how"]) for r in plan["repos"]] == [("demo", "GH-2-Branch", "home")]
    by = {r["key"]: r for r in plan["rows"]}
    assert set(by["GH-3"]) == {"key", "is_branch_ticket", "status", "summary", "worktrees", "pr", "waits_on", "stray", "repo", "ref"}
    assert (by["GH-3"]["repo"], by["GH-3"]["ref"]) == ("demo", "o/demo#3")
    assert by["GH-2"]["is_branch_ticket"] and by["GH-3"]["pr"]["number"] == 12 and by["GH-3"]["waits_on"] == []
    assert [r["key"] for r in plan["rows"]] == ["GH-2", "GH-3", "GH-4", "GH-5", "GH-6"]
    # Without gh, what is known here, and the reason.
    monkeypatch.setattr(grove_mod, "gh_exe", lambda: None)
    text = run(grove_mod, capsys, "epic", "GH-1")
    assert "GitHub not read (gh not on PATH)" in text and "GH-2 *" in text


def test_start_cuts_the_step_from_the_branch_and_briefs_its_claude(sb, ghrepo, grove_mod, issues, gh, capsys, monkeypatch):
    integration(sb, grove_mod, capsys)
    opened = []
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "herdr_cli", lambda: "herdr")
    monkeypatch.setattr(grove_mod, "herdr_open", lambda repo, path, label, focus=False, model=None, prompt=None, agent=None, mode=None:
                        opened.append((repo, path.name, focus, prompt)) or True)
    gh.heads = {"GH-5-Chat": gh_pr(11, "GH-5-Chat", "GH-2-Branch", state="MERGED")}
    out = run(grove_mod, capsys, "epic", "#1", "--start", "#4")
    assert 'ShortName SessionsLiveTerminal (from "Sessions and the live terminal")' in out
    assert "-b GH-4-SessionsLiveTerminal origin/GH-2-Branch   (base GH-2-Branch, from epic GH-1)" in out
    brief = sb.home / ".grove" / "briefs" / "demo-GH-4-SessionsLiveTerminal.md"
    text = brief.read_text(encoding="utf-8")
    assert opened == [("demo", "GH-4-SessionsLiveTerminal", False, f"Read your brief at {brief} and follow it.")]
    assert "step GH-4 of epic GH-1" in text and "epic GH-1 (The Android app)" in text
    assert "gh issue view 4 -R o/demo --comments" in text and "gh issue view 1 -R o/demo --comments" in text
    assert "GH-5: PR #11" in text and "getJiraIssue" not in text and "move GH-4" not in text
    assert 'herdr workspace "GH-2-Branch (demo)"' in text
    # Again: started, so focused. Refusals make nothing.
    opened.clear()
    assert "GH-4 is started already" in run(grove_mod, capsys, "epic", "GH-1", "--start", "GH-4", "Other")
    assert opened[0][2] is True
    assert "GH-9 is not a child of GH-1 in GitHub (its children: GH-2, GH-3, GH-4, GH-5, GH-6)" in run(
        grove_mod, capsys, "epic", "GH-1", "--start", "GH-9", ok=False)
    assert "is the integration branch's own ticket (GH-2-Branch)" in run(grove_mod, capsys, "epic", "GH-1", "--start", "GH-2", ok=False)
    assert "GH-5 is Done already" in run(grove_mod, capsys, "epic", "GH-1", "--start", "GH-5", ok=False)
    assert "Invalid step" in run(grove_mod, capsys, "epic", "GH-1", "--start", "PROJ-4", ok=False)
    assert "No integration branch is recorded for GH-7" in run(grove_mod, capsys, "epic", "GH-7", "--start", "GH-4", "--repo", "demo", ok=False)


def step_in_flight(sb, grove_mod, capsys, gh, key="GH-3", short="Push", pr=12):
    """The step's worktree cut from the branch, one commit pushed, its PR into the
    branch; the integration PR #10, a draft; a merge lands the step's commit on origin's branch."""
    run(grove_mod, capsys, "new-ticket", "demo", key, short)
    wt = sb.dev / "demo" / f"{key}-{short}"
    sha = sb.commit(wt, {"step.txt": "x\n"}, "step")
    sb.git("push", "-q", "-u", "origin", f"{key}-{short}", cwd=wt)
    gh.heads = {"GH-2-Branch": gh_pr(10, "GH-2-Branch", "main", draft=True),
                f"{key}-{short}": gh_pr(pr, f"{key}-{short}", "GH-2-Branch", review="APPROVED")}
    gh.bodies["10"] = "The integration branch of GH-1.\n\n" + TRAILER
    gh.on_merge = lambda: sb.git("push", "-q", "origin", f"{key}-{short}:GH-2-Branch", cwd=wt)
    return sha


def test_merge_lands_the_step_and_closes_its_issue_and_syncs_the_plan(sb, ghrepo, grove_mod, issues, gh, capsys):
    integration(sb, grove_mod, capsys)
    sha = step_in_flight(sb, grove_mod, capsys, gh)
    out = run(grove_mod, capsys, "epic", "GH-1", "--merge", "#3")
    assert gh.ran[0] == ["pr", "merge", "12", "--merge"]
    assert sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "GH-2-Branch") == sha
    # A PR into a branch other than the default does not close its issue: grove does, as completed.
    assert issues.closed == [(3, "completed")] and issues.issues[3]["state"] == "CLOSED"
    for stage in ("1/4 merging #12 into GH-2-Branch", "2/4 pulling GH-2-Branch", "3/4 GH-3 -> Done", "4/4 the integration PR's Plan"):
        assert stage in out
    body = gh.bodies["10"]
    assert body.startswith("The integration branch of GH-1.\n\n<!-- grove:plan") and body.rstrip().endswith(TRAILER)
    assert "The integration branch of epic [GH-1](https://github.com/o/demo/issues/1): The Android app." in body
    assert "- [x] [GH-3](https://github.com/o/demo/issues/3) Push notices: Done, #12 merged" in body
    assert "- [ ] [GH-4](https://github.com/o/demo/issues/4) Sessions and the live terminal: Open" in body
    assert "- [x] [GH-6](https://github.com/o/demo/issues/6) Settings: Declined" in body
    assert "This branch's own ticket: [GH-2](https://github.com/o/demo/issues/2) The module (Open)" in body
    assert "3 of 4 steps done." in body
    # Again: merged and closed already; nothing more is run.
    gh.ran.clear()
    out = run(grove_mod, capsys, "epic", "GH-1", "--merge", "GH-3")
    assert "#12 is merged into GH-2-Branch already" in out and "GH-3 is Done already" in out and "Plan is current" in out
    assert gh.ran == []
    # Refusals: the branch ticket, a stranger, a step with no PR.
    assert "is the integration branch's own ticket" in run(grove_mod, capsys, "epic", "GH-1", "--merge", "GH-2", ok=False)
    assert "GH-9 is not a child of GH-1" in run(grove_mod, capsys, "epic", "GH-1", "--merge", "GH-9", ok=False)
    assert "GH-4 has no PR into GH-2-Branch" in run(grove_mod, capsys, "epic", "GH-1", "--merge", "GH-4", ok=False)


def test_done_closes_a_step_with_no_pr_of_its_own(sb, ghrepo, grove_mod, issues, gh, capsys):
    integration(sb, grove_mod, capsys)
    step_in_flight(sb, grove_mod, capsys, gh)
    out = run(grove_mod, capsys, "epic", "GH-1", "--done", "GH-4")
    assert "GH-4 -> Done (GitHub only)" in out and issues.closed == [(4, "completed")]
    assert "- [x] [GH-4](https://github.com/o/demo/issues/4)" in gh.bodies["10"]
    assert "GH-3's PR #12 is open: --merge merges it" in run(grove_mod, capsys, "epic", "GH-1", "--done", "GH-3", ok=False)
    assert "GH-5 is Done already" in run(grove_mod, capsys, "epic", "GH-1", "--done", "GH-5")
    assert issues.closed == [(4, "completed")]


def test_sync_pr_writes_the_plan_once(sb, ghrepo, grove_mod, issues, gh, capsys):
    integration(sb, grove_mod, capsys)
    assert "GH-2-Branch has no PR yet" in run(grove_mod, capsys, "epic", "GH-1", "--sync-pr", ok=False)
    step_in_flight(sb, grove_mod, capsys, gh)
    gh.bodies["10"] = "Intro.\n\n<!-- grove:plan: old -->\n## Plan\nstale\n<!-- /grove:plan -->\n\n## Notes\nkept"
    out = run(grove_mod, capsys, "epic", "GH-1", "--sync-pr")
    body = gh.bodies["10"]
    assert "#10's Plan updated: 2 of 4 steps done" in out and "stale" not in body and body.endswith("## Notes\nkept")
    assert "- [ ] [GH-3](https://github.com/o/demo/issues/3) Push notices: Open, #12 open, approved" in body
    gh.ran.clear()
    assert "#10's Plan is current" in run(grove_mod, capsys, "epic", "GH-1", "--sync-pr") and gh.ran == []


def test_add_creates_the_issue_and_lists_it_in_the_task_list(sb, ghrepo, grove_mod, issues, gh, capsys):
    integration(sb, grove_mod, capsys)
    step_in_flight(sb, grove_mod, capsys, gh)
    out = run(grove_mod, capsys, "epic", "GH-1", "--add", "Trip sheet:  export to PDF ", "--after", "#3", "--label", "app",
              "--what", "- a PDF\n- a button")
    create = next(a for a in gh.ran if a[:2] == ["issue", "create"])
    assert create[:7] == ["issue", "create", "-R", SLUG, "--title", "Trip sheet: export to PDF", "--body-file"]
    assert create[-4:] == ["--assignee", "@me", "--label", "app"]
    assert "GH-40 created: Trip sheet: export to PDF" in out and "an issue of o/demo, open, assigned to you, labels app" in out
    new = issues.issues[40]
    assert new["labels"] == [{"name": "app"}] and new["assignee"] == "@me"
    assert new["body"] == ("## Why\n\nA step of #1: The Android app.\n\n## What\n\n- a PDF\n- a button\n\n"
                           "## Done when\n\n- Merged into GH-2-Branch.\n\n## Builds on\n\n- #3: comes first.\n")
    # Listed right after --after's item; the rest of the body is as it was.
    lines = issues.issues[1]["body"].splitlines()
    assert lines[lines.index("- [ ] #3 Push notices") + 1] == "- [ ] #40 Trip sheet: export to PDF"
    assert len(lines) == len(EPIC_BODY.splitlines()) + 1 and "listed in GH-1's task list, right after GH-3" in out
    assert "- [ ] [GH-40](https://github.com/o/demo/issues/40) Trip sheet: export to PDF: Open" in gh.bodies["10"]
    assert [c["key"] for c in grove_mod.github_epic(SLUG, "GH-1")[0]["children"]][:3] == ["GH-2", "GH-3", "GH-40"]
    # No --after: last. An epic with sub-issues gets it as one too.
    issues.subs[1] = [3]
    out = run(grove_mod, capsys, "epic", "GH-1", "--add", "Print")
    assert issues.issues[1]["body"].splitlines()[-1].startswith("Mentions of")   # after the last task item, before the prose
    assert "- [ ] #41 Print" in issues.issues[1]["body"]
    assert issues.sub_posts == [(1, 41)] and "a sub-issue of GH-1" in out
    # Refusals write nothing.
    before = len(gh.ran)
    assert "--after GH-9: not a child of GH-1" in run(grove_mod, capsys, "epic", "GH-1", "--add", "X", "--after", "GH-9", ok=False)
    assert "--add takes the step's summary" in run(grove_mod, capsys, "epic", "GH-1", "--add", " ", ok=False)
    assert len(gh.ran) == before


def test_add_to_an_epic_with_no_task_list_makes_one(grove_mod):
    g = grove_mod
    assert g.with_task_item("", "- [ ] #5 A", None) == "## Steps\n\n- [ ] #5 A\n"
    assert g.with_task_item("Intro", "- [ ] #5 A", "3") == "Intro\n\n## Steps\n\n- [ ] #5 A\n"
    assert g.with_task_item("- [ ] #1 a\n- [ ] #2 b\nEnd", "- [ ] #5 A", "1") == "- [ ] #1 a\n- [ ] #5 A\n- [ ] #2 b\nEnd\n"
    assert g.with_task_item("- [ ] #1 a\n- [ ] #2 b", "- [ ] #5 A", None) == "- [ ] #1 a\n- [ ] #2 b\n- [ ] #5 A\n"
    assert g.task_list_numbers("- [x] #12 a\n* [ ] #12 b\n- #13 plain\n- [ ] no ref", SLUG) == [12]


def test_link_and_unlink_take_a_github_epic(sb, ghrepo, grove_mod, issues, capsys):
    run(grove_mod, capsys, "new-ticket", "demo", "GH-2", "Branch")
    out = run(grove_mod, capsys, "epic", "#1", "--link", "GH-2", "--repo", "demo")
    assert "GH-2-Branch is GH-1's integration branch" in out
    assert sb.git("config", "--get", "branch.GH-2-Branch.grove-epic", cwd=sb.dev / "demo" / "main") == "GH-1"
    assert "GH-2-Branch (demo) is no longer GH-1's integration branch" in run(grove_mod, capsys, "epic", "GH-1", "--unlink", "--repo", "demo")
    assert "Invalid epic" in run(grove_mod, capsys, "epic", "PROJ-1", "--link", "GH-2", "--repo", "demo", ok=False)


# Behaviours of a GitHub epic grove has had since GH-33, each pinned here; a
# "userspace change" commit changes one (README: Epics across repos).

def test_a_step_matches_only_its_own_repos_worktree_of_its_number(sb, ghrepo, grove_mod, issues, gh, capsys):
    integration(sb, grove_mod, capsys)
    sb.add_repo("other", tracker={"type": "github", "repo": "o/other"})
    run(grove_mod, capsys, "new-ticket", "other", "GH-3", "Elsewhere")   # o/other#3: another issue altogether
    row = next(r for r in grove_mod.epic_plan("GH-1", "demo")["rows"] if r["key"] == "GH-3")
    assert row["worktrees"] == []
    run(grove_mod, capsys, "new-ticket", "demo", "GH-3", "Push")
    row = next(r for r in grove_mod.epic_plan("GH-1", "demo")["rows"] if r["key"] == "GH-3")
    assert [(w["repo"], w["folder"], w["elsewhere"]) for w in row["worktrees"]] == [("demo", "GH-3-Push", False)]


def test_an_own_repo_full_ref_in_the_task_list_is_a_step(grove_mod, ghrepo, issues):
    assert grove_mod.task_list_refs("- [ ] o/demo#11 own\n- [ ] #12 a", SLUG, {"o/app"}) == [(SLUG, 11), (SLUG, 12)]
    issues.add(11, "Own, by full ref")
    issues.issues[1]["body"] += "- [ ] o/demo#11 Own, by full ref\n"
    info, _ = grove_mod.github_epic(SLUG, "GH-1")
    assert info["children"][-1]["key"] == "GH-11"   # its key is GH-11, like any of the repo's own steps'
    assert grove_mod.task_list_numbers("- [ ] o/demo#11 own", SLUG) == []   # the old reader, kept as it was


def test_a_sub_issue_is_read_as_its_own_repos_issue(grove_mod, ghrepo, issues):
    issues.subs[1] = [("other/repo", 9), (SLUG, 4)]
    info, _ = grove_mod.github_epic(SLUG, "GH-1")
    # other/repo#9 is no issue of o/demo (and no repo grove knows): no step, not GH-9.
    assert [c["key"] for c in info["children"]][:2] == ["GH-4", "GH-2"] and "GH-9" not in [c["key"] for c in info["children"]]
    assert info["sub_issues"] is True


def fork(sb, base, name="fork", slug=SLUG, resolved=False):
    """A remote of the base clone on GitHub (<slug>), its URL rewritten to the
    sandbox's bare origin so fetch and push still work, and, resolved, the one
    gh resolves as base (gh repo set-default)."""
    url = f"https://github.com/{slug}"
    sb.git("remote", "add", name, url, cwd=base)
    sb.git("config", f"url.{sb.origin / 'demo.git'}.insteadOf", url, cwd=base)
    if resolved:
        sb.git("config", f"remote.{name}.gh-resolved", "base", cwd=base)


def test_pr_home_finds_a_fork(sb, grove_mod):
    g = grove_mod
    # Cloned from a repo not on GitHub, no other remote: nowhere, through origin, as before.
    base = sb.add_repo("demo", tracker={"type": "github", "repo": SLUG})
    assert g.pr_home("demo") == ("", "origin") and g.pr_repo_args("demo") == [] and g.repo_slugs("demo") == []
    # The tracker's repo is a remote of the clone: the PRs are there.
    fork(sb, base)
    assert g.pr_home("demo") == (SLUG, "fork") and g.pr_repo_args("demo") == ["-R", SLUG] and g.repo_slugs("demo") == [SLUG]


def test_pr_home_without_the_tracker_follows_gh_then_the_url(sb, grove_mod):
    g = grove_mod
    base = sb.add_repo("demo", tracker={"type": "github", "repo": "o/issues"})
    entry = next(r for r in sb.repos if r["name"] == "demo")
    entry["url"] = "https://github.com/up/demo.git"
    sb.save_repos()
    sb.git("remote", "set-url", "origin", "https://github.com/up/demo.git", cwd=base)
    # Cloned straight from its own GitHub repo: its URL's, through origin.
    assert g.pr_home("demo") == ("up/demo", "origin") and g.repo_slugs("demo") == ["up/demo"]
    # A fork gh resolves as base (the tracker, o/issues, is no remote): the fork's.
    fork(sb, base, "mine", "me/demo", resolved=True)
    assert g.pr_home("demo") == ("me/demo", "mine") and g.repo_slugs("demo") == ["me/demo", "up/demo"]


def test_an_epic_in_a_fork_reads_and_writes_its_prs_there(sb, ghrepo, grove_mod, issues, gh, capsys):
    fork(sb, ghrepo)
    integration(sb, grove_mod, capsys)
    step_in_flight(sb, grove_mod, capsys, gh)
    out = run(grove_mod, capsys, "epic", "GH-1")
    assert "as last fetched" not in out  # fork/main not fetched yet: no counts, rather than origin's main
    sb.git("fetch", "-q", "fork", cwd=ghrepo)
    out = run(grove_mod, capsys, "epic", "GH-1")
    assert "integration PR      #10 draft -> main" in out and "(fork/main as last fetched)" in out
    assert gh.repos and set(gh.repos) == {SLUG}
    gh.repos.clear()
    run(grove_mod, capsys, "epic", "GH-1", "--merge", "#3")
    assert gh.ran[0] == ["pr", "merge", "12", "-R", SLUG, "--merge"]
    assert "Plan is current" in run(grove_mod, capsys, "epic", "GH-1", "--sync-pr")  # --merge synced it, through the fork
    assert set(gh.repos) == {SLUG}
    brief = grove_mod.step_brief("demo", {"key": "GH-1", "summary": "x"}, {"key": "GH-4"}, "GH-2-Branch", [], "GH-2-Branch (demo)",
                                 folder="GH-4-Sessions", tracker={"type": "github", "repo": SLUG})
    assert "git push -u fork GH-4-Sessions" in brief
