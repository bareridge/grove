"""Epics: a Jira epic whose children are the steps, one integration branch (the
branch ticket's) that alone merges to main, each step cut from it.

new-ticket --epic and grove epic --link record the branch as
branch.<name>.grove-epic; new-ticket then cuts the epic's other children from it
without --base (their parent read from Jira), and grove epic shows the plan.
Jira, gh and herdr are faked in-process (grove_mod), so nothing leaves the sandbox.
"""
from __future__ import annotations

import importlib.util
import os

import pytest


@pytest.fixture
def grove_mod(sb, monkeypatch):
    """The sandbox's grove.py as a module, with the sandbox's environment."""
    for k in list(os.environ):
        if k not in sb.env:
            monkeypatch.delenv(k)
    for k, v in sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location(f"grove_epic_{id(sb)}", sb.tool / "grove.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Jira:
    """What Jira answers: each ticket's parent, and each epic with its children."""

    def __init__(self, g, monkeypatch):
        self.parents: dict[str, str | None] = {}
        self.epics: dict[str, dict] = {}
        self.down = False
        self.asked: list[str] = []
        monkeypatch.setattr(g, "jira_headers", lambda: {"Authorization": "Basic fake"})
        monkeypatch.setattr(g, "jira_parent", self.parent)
        monkeypatch.setattr(g, "jira_epic", self.epic)

    def parent(self, key, hdr):
        self.asked.append(key)
        return (None, "unreachable") if self.down else (self.parents.get(key), "")

    def epic(self, key, hdr):
        return (self.epics[key], "") if key in self.epics else (None, "not found")


@pytest.fixture
def jira(grove_mod, monkeypatch):
    return Jira(grove_mod, monkeypatch)


def run(g, capsys, *args, cwd=None, ok=True):
    """grove <args> in-process (its Jira faked); (exit code, stdout + stderr)."""
    old = os.getcwd()
    if cwd:
        os.chdir(cwd)
    try:
        code = g.main(list(args))
    finally:
        os.chdir(old)
    out = capsys.readouterr()
    assert code == (0 if ok else 1), out.out + out.err
    return out.out + out.err


def integration(sb, key="PROJ-2", short="Branch", epic="PROJ-1"):
    """The branch ticket's worktree, recorded as the epic's integration branch, with one commit, pushed."""
    r = sb.grove("new-ticket", "demo", key, short, "--no-jira", "--epic", epic)
    wt = sb.dev / "demo" / f"{key}-{short}"
    sha = sb.commit(wt, {"integration.txt": "x\n"}, "integration")
    sb.git("push", "-q", "-u", "origin", f"{key}-{short}", cwd=wt)
    return r, wt, sha


def test_new_ticket_epic_records_the_link_and_is_cut_from_main(sb, repo):
    r, wt, _ = integration(sb)
    assert "-b PROJ-2-Branch main\n" in r.out
    assert "PROJ-2-Branch is PROJ-1's integration branch (branch.PROJ-2-Branch.grove-epic)" in r.out
    assert sb.git("config", "--get", "branch.PROJ-2-Branch.grove-epic", cwd=repo) == "PROJ-1"
    # One branch per epic: another --epic for it is refused before anything is made.
    assert "integration branch in demo is already PROJ-2-Branch" in sb.grove("new-ticket", "demo", "PROJ-5", "Other", "--no-jira",
                                                                            "--epic", "PROJ-1", ok=False).err
    assert not (sb.dev / "demo" / "PROJ-5-Other").exists()
    assert "Invalid epic key" in sb.grove("new-ticket", "demo", "PROJ-5", "Other", "--epic", "epic1", ok=False).err


def test_a_step_is_cut_from_its_epics_branch_without_base(sb, repo, grove_mod, jira, capsys):
    _, _, sha = integration(sb)
    jira.parents.update({"PROJ-3": "PROJ-1", "PROJ-4": None, "PROJ-6": "PROJ-9", "PROJ-2": "PROJ-1"})
    out = run(grove_mod, capsys, "new-ticket", "demo", "PROJ-3", "Step", "--no-jira")
    assert "-b PROJ-3-Step origin/PROJ-2-Branch   (base PROJ-2-Branch, from epic PROJ-1)" in out
    assert sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "PROJ-3-Step") == sha
    assert sb.git("config", "--get", "branch.PROJ-3-Step.grove-base", cwd=repo) == "PROJ-2-Branch"
    # No parent, or an epic with no branch here: main, as ever.
    for key in ("PROJ-4", "PROJ-6"):
        out = run(grove_mod, capsys, "new-ticket", "demo", key, "Plain", "--no-jira")
        assert f"-b {key}-Plain main\n" in out and "recorded" not in out
    # An explicit --base wins, and Jira is not asked.
    jira.asked.clear()
    out = run(grove_mod, capsys, "new-ticket", "demo", "PROJ-7", "Explicit", "--no-jira", "--base", "main")
    assert "-b PROJ-7-Explicit main\n" in out and jira.asked == []


def test_jira_is_read_only_where_an_epic_is_recorded(sb, repo, grove_mod, jira, capsys):
    out = run(grove_mod, capsys, "new-ticket", "demo", "PROJ-3", "NoEpicsHere", "--no-jira")
    assert jira.asked == [] and "-b PROJ-3-NoEpicsHere main\n" in out
    integration(sb)
    jira.down = True
    out = run(grove_mod, capsys, "new-ticket", "demo", "PROJ-4", "Step", "--no-jira", ok=False)
    assert "Cannot read PROJ-4's parent in Jira (unreachable)" in out and "Give --base <branch>" in out
    assert not (sb.dev / "demo" / "PROJ-4-Step").exists()


def test_without_a_token_grove_says_so_and_cuts_from_main(sb, repo):
    integration(sb)
    r = sb.grove("new-ticket", "demo", "PROJ-3", "Step", "--no-jira")  # the sandbox has no Jira token
    assert "PROJ-3's epic not read (no JIRA_EMAIL / JIRA_API_TOKEN). If it is a step of PROJ-1, give --base" in r.out
    assert "-b PROJ-3-Step main\n" in r.out


def test_link_and_unlink(sb, repo):
    sb.grove("new-ticket", "demo", "PROJ-2", "Branch", "--no-jira")
    wt = sb.dev / "demo" / "PROJ-2-Branch"
    # From the integration branch's own checkout, no branch named.
    r = sb.grove("epic", "PROJ-1", "--link", cwd=wt)
    assert "PROJ-2-Branch is PROJ-1's integration branch" in r.out
    assert sb.git("config", "--get", "branch.PROJ-2-Branch.grove-epic", cwd=repo) == "PROJ-1"
    # By ticket key from anywhere, with --repo; one branch per epic.
    sb.grove("new-ticket", "demo", "PROJ-8", "Other", "--no-jira")
    assert "already PROJ-2-Branch: --unlink it first" in sb.grove("epic", "PROJ-1", "--link", "PROJ-8", "--repo", "demo", ok=False).err
    assert "PROJ-2-Branch (demo) is no longer PROJ-1's integration branch" in sb.grove("epic", "PROJ-1", "--unlink").out
    assert sb.git("config", "--default", "", "--get", "branch.PROJ-2-Branch.grove-epic", cwd=repo) == ""
    sb.grove("epic", "PROJ-1", "--link", "PROJ-8", "--repo", "demo")
    assert sb.git("config", "--get", "branch.PROJ-8-Other.grove-epic", cwd=repo) == "PROJ-1"
    # Refusals: no epic, a repo-less shell, a name that is nothing, main itself.
    assert "give the epic" in sb.grove("epic", "--link", "PROJ-8", "--repo", "demo", ok=False).err
    assert "Which repo?" in sb.grove("epic", "PROJ-3", "--link", "PROJ-8", ok=False).err
    assert "No worktree or branch nope in demo" in sb.grove("epic", "PROJ-3", "--link", "nope", "--repo", "demo", ok=False).err
    assert "an integration branch is a ticket's" in sb.grove("epic", "PROJ-3", "--link", cwd=repo, ok=False).err
    assert "No integration branch is recorded for PROJ-3" in sb.grove("epic", "PROJ-3", "--unlink", ok=False).err


def test_epic_needs_jira_for_the_plan(sb, repo):
    integration(sb)
    sb.grove("new-ticket", "demo", "PROJ-3", "Step", "--no-jira", "--base", "PROJ-2-Branch")
    r = sb.grove("epic", "PROJ-1")
    assert "Jira not read (needs JIRA_EMAIL and JIRA_API_TOKEN" in r.text
    assert "integration branch  PROJ-2-Branch (demo): 1 ahead of main, 0 behind" in r.out
    # What is known here without Jira: the branch ticket and the worktrees cut from the branch.
    assert "PROJ-2 *" in r.out and "PROJ-3-Step" in r.out


def test_epic_shows_the_plan(sb, repo, grove_mod, jira, monkeypatch, capsys):
    integration(sb)
    sb.grove("new-ticket", "demo", "PROJ-3", "Trip", "--no-jira", "--base", "PROJ-2-Branch")
    sb.grove("new-ticket", "demo", "PROJ-5", "Wrong", "--no-jira")             # a child cut from main by mistake
    sb.grove("new-quick", "demo", "Tweak", "--base", "PROJ-2-Branch")           # cut from the branch, no child
    jira.epics["PROJ-1"] = {"key": "PROJ-1", "summary": "PDF processes", "status": "Backlog", "type": "Epic", "children": [
        {"key": "PROJ-2", "summary": "The module", "status": "In Progress", "type": "Task"},
        {"key": "PROJ-4", "summary": "Drivers page", "status": "Done", "type": "Task"},
        {"key": "PROJ-3", "summary": "Trip sheet", "status": "In Progress", "type": "Task"},
        {"key": "PROJ-5", "summary": "Print", "status": "Backlog", "type": "Task"}]}

    def pr(n, head, base, state="OPEN", draft=False):
        return {"number": n, "title": head, "state": state, "isDraft": draft, "reviewDecision": "", "headRefName": head,
                "baseRefName": base, "url": f"https://example.invalid/pull/{n}", "statusCheckRollup": []}
    heads = {"PROJ-2-Branch": pr(10, "PROJ-2-Branch", "main", draft=True), "PROJ-3-Trip": pr(12, "PROJ-3-Trip", "PROJ-2-Branch")}
    asked = []
    monkeypatch.setattr(grove_mod, "repo_prs", lambda repo, branches: (asked.append(sorted(branches)) or
                                                                      {b: heads[b] for b in branches if b in heads}, ""))
    monkeypatch.setattr(grove_mod, "gh_json", lambda args, cwd=None: (
        [pr(11, "PROJ-4-Drivers", "PROJ-2-Branch", "MERGED"), pr(9, "quick-Other", "main")], "") if args[:3] == ["pr", "list", "--base"] else (None, "?"))
    monkeypatch.setattr(grove_mod, "herdr_state", lambda: (None, None, "herdr not found"))

    out = run(grove_mod, capsys, "epic", "PROJ-1")
    lines = out.splitlines()
    assert lines[0] == "PROJ-1  PDF processes  (Backlog)"
    assert lines[1] == "integration branch  PROJ-2-Branch (demo): 1 ahead of main, 0 behind (origin/main as last fetched)"
    assert lines[2] == "integration PR      #10 draft -> main  https://example.invalid/pull/10"
    table = lines[lines.index(next(ln for ln in lines if ln.startswith("KEY"))) + 1:]
    rows = {ln.split()[0]: ln for ln in table if ln.startswith(("PROJ-", "-  "))}
    assert "PROJ-2-Branch" in rows["PROJ-2"] and "#10 draft" in rows["PROJ-2"] and "-> main" not in rows["PROJ-2"]
    assert "Done" in rows["PROJ-4"] and "#11 merged" in rows["PROJ-4"]          # its branch gone: the PR into the integration branch
    assert "PROJ-3-Trip" in rows["PROJ-3"] and "#12 open" in rows["PROJ-3"]
    assert "PROJ-5-Wrong" in rows["PROJ-5"]
    assert "quick-Tweak" in rows["-"] and "(not a child)" in rows["-"]
    # In the epic's order, the branch ticket marked.
    assert [k for k in rows] == ["PROJ-2", "PROJ-4", "PROJ-3", "PROJ-5", "-"]
    assert "PROJ-2 *" in out and "* PROJ-2: the integration branch's own ticket" in out
    assert "1 of 3 steps done; open: PROJ-3, PROJ-5 + PROJ-2 (the branch)" in out
    assert "PROJ-5-Wrong is not cut from PROJ-2-Branch" in out
    assert asked == [["PROJ-2-Branch", "PROJ-3-Trip", "PROJ-5-Wrong", "quick-Tweak"]]  # one request for every head

    # In a step's checkout (or the branch's), the epic is the one it belongs to.
    assert run(grove_mod, capsys, "epic", cwd=sb.dev / "demo" / "PROJ-3-Trip").splitlines()[0] == "PROJ-1  PDF processes  (Backlog)"
    assert run(grove_mod, capsys, "epic", cwd=sb.dev / "demo" / "PROJ-2-Branch").splitlines()[0] == "PROJ-1  PDF processes  (Backlog)"
    jira.parents["PROJ-5"] = "PROJ-1"   # cut from main, but Jira knows its parent
    assert run(grove_mod, capsys, "epic", cwd=sb.dev / "demo" / "PROJ-5-Wrong").splitlines()[0] == "PROJ-1  PDF processes  (Backlog)"
    assert "main is no epic's integration branch or step" in run(grove_mod, capsys, "epic", cwd=repo, ok=False)
    assert "Which epic?" in run(grove_mod, capsys, "epic", cwd=sb.root, ok=False)


# --- WAITS ON, --json and --start ------------------------------------------------

def child(key, summary, status, blocked_by=()):
    return {"key": key, "summary": summary, "status": status, "type": "Task", "blocked_by": [list(b) for b in blocked_by]}


def plan_world(sb, jira):
    """PROJ-1 with PROJ-2-Branch as its integration branch (pushed) and five children:
    PROJ-3 Done, PROJ-4 Backlog waiting on PROJ-3 (Done) and on PROJ-9 (no child), PROJ-5
    Backlog waiting on PROJ-6 (In Progress)."""
    integration(sb)
    jira.epics["PROJ-1"] = {"key": "PROJ-1", "summary": "PDF processes", "status": "In Progress", "type": "Epic", "children": [
        child("PROJ-2", "The module", "In Progress"),
        child("PROJ-3", "Drivers page", "Done"),
        child("PROJ-4", "Trip sheet export for the drivers", "Backlog", [("PROJ-3", "Done"), ("PROJ-9", "Backlog")]),
        child("PROJ-5", "Print", "Backlog", [("PROJ-6", "In Progress")]),
        child("PROJ-6", "Fuel", "In Progress")]}


def test_jira_epic_reads_the_blocks_links(grove_mod, monkeypatch):
    """The children's "is blocked by" links: Blocks links whose other issue is the inward one."""
    asked = []

    def jira_get(path, hdr, body=None):
        asked.append((path, body))
        if path.startswith("issue/PROJ-1"):
            return {"key": "PROJ-1", "fields": {"summary": "Epic", "status": {"name": "Backlog"}, "issuetype": {"name": "Epic"}}}, ""
        blocks = {"name": "Blocks", "inward": "is blocked by", "outward": "blocks"}
        return {"issues": [
            {"key": "PROJ-3", "fields": {"summary": "A", "status": {"name": "Done"}, "issuetype": {"name": "Task"}, "issuelinks": [
                {"type": blocks, "outwardIssue": {"key": "PROJ-4", "fields": {"status": {"name": "Backlog"}}}}]}},
            {"key": "PROJ-4", "fields": {"summary": "B", "status": {"name": "Backlog"}, "issuetype": {"name": "Task"}, "issuelinks": [
                {"type": blocks, "inwardIssue": {"key": "PROJ-3", "fields": {"status": {"name": "Done"}}}},
                {"type": {"name": "Relates", "inward": "relates to"}, "inwardIssue": {"key": "PROJ-7"}}]}},
        ]}, ""
    monkeypatch.setattr(grove_mod, "jira_get", jira_get)
    info, why = grove_mod.jira_epic("PROJ-1", {})
    assert why == "" and [c["blocked_by"] for c in info["children"]] == [[], [["PROJ-3", "Done"]]]
    assert "issuelinks" in asked[1][1]["fields"]


def test_epic_shows_what_each_step_waits_on_and_json(sb, repo, grove_mod, jira, capsys):
    import json
    plan_world(sb, jira)
    sb.grove("new-quick", "demo", "Tweak", "--base", "PROJ-2-Branch")
    out = run(grove_mod, capsys, "epic", "PROJ-1")
    header = next(ln for ln in out.splitlines() if ln.startswith("KEY"))
    assert header.split() == ["KEY", "STATUS", "WORKTREE", "AGENT", "PR", "WAITS", "ON", "SUMMARY"]
    rows = {ln.split()[0]: ln for ln in out.splitlines() if ln.startswith(("PROJ-", "-  "))}
    assert "PROJ-3 (Done)" in rows["PROJ-4"] and "PROJ-9" not in rows["PROJ-4"]  # a link to no sibling is no step's
    assert "PROJ-6 (In Progress)" in rows["PROJ-5"]
    assert "1 of 4 steps done; open: PROJ-4, PROJ-5, PROJ-6 + PROJ-2 (the branch)" in out

    plan = json.loads(run(grove_mod, capsys, "epic", "PROJ-1", "--json"))
    assert (plan["epic"], plan["branch"], plan["branch_key"], plan["branch_folder"]) == ("PROJ-1", "PROJ-2-Branch", "PROJ-2", "PROJ-2-Branch")
    assert (plan["ahead"], plan["behind"], plan["done"], plan["steps"]) == (1, 0, 1, 4)
    by = {r["key"] or r["worktrees"][0]["folder"]: r for r in plan["rows"]}
    assert by["PROJ-2"]["is_branch_ticket"] and by["PROJ-2"]["worktrees"][0]["folder"] == "PROJ-2-Branch"
    assert by["PROJ-4"]["waits_on"] == [["PROJ-3", "Done"]] and grove_mod.open_waits(by["PROJ-4"]) == []
    assert grove_mod.open_waits(by["PROJ-5"]) == [["PROJ-6", "In Progress"]]
    assert by["quick-Tweak"]["stray"] and by["quick-Tweak"]["status"] == "(not a child)"
    assert [r["key"] for r in plan["rows"]] == ["PROJ-2", "PROJ-3", "PROJ-4", "PROJ-5", "PROJ-6", None]
    # Which grove it came from, at the top (grove info's object); the plan's own fields are as they were.
    assert list(plan)[0] == "grove" and plan["grove"]["contracts"]["epic"] == 1
    assert plan["grove"]["features"]["epics"] == {"available": True, "why": ""}


def test_start_refuses_what_is_no_step_and_a_step_still_waiting(sb, repo, grove_mod, jira, capsys):
    plan_world(sb, jira)
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-8", ok=False)
    assert "PROJ-8 is not a child of PROJ-1 in Jira (its children: PROJ-2, PROJ-3, PROJ-4, PROJ-5, PROJ-6)" in out
    assert "is the integration branch's own ticket (PROJ-2-Branch), not a step" in run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-2", ok=False)
    assert "PROJ-5 waits on PROJ-6 (In Progress): not Done yet" in run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-5", ok=False)
    assert "PROJ-3 is Done already" in run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-3", ok=False)
    assert "--start takes a step's key" in run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-4", "A", "B", ok=False)
    assert not [p.name for p in (sb.dev / "demo").iterdir() if p.name not in ("main", "PROJ-2-Branch")]
    # No epic recorded, or no token: said so, nothing made.
    assert "No integration branch is recorded for PROJ-7" in run(grove_mod, capsys, "epic", "PROJ-7", "--start", "PROJ-4", ok=False)
    grove_mod.jira_headers = lambda: None
    assert "--base PROJ-2-Branch" in run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-4", ok=False)


def test_start_cuts_the_step_from_the_branch_and_briefs_its_claude(sb, repo, grove_mod, jira, capsys, monkeypatch):
    plan_world(sb, jira)
    opened = []
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setattr(grove_mod, "herdr_cli", lambda: "herdr")
    monkeypatch.setattr(grove_mod, "herdr_state", lambda: (None, None, "faked"))
    monkeypatch.setattr(grove_mod, "herdr_open", lambda repo, path, label, focus=False, model=None, prompt=None, agent=None, mode=None:
                        opened.append((repo, path.name, focus, prompt)) or True)
    moved = []
    monkeypatch.setattr(grove_mod, "jira_transition", lambda key, target: moved.append((key, target)) or True)
    # PROJ-3's PR merged into the branch: the brief names it.
    merged = {"number": 11, "title": "Drivers", "state": "MERGED", "isDraft": False, "reviewDecision": "", "headRefName": "PROJ-3-Drivers",
              "baseRefName": "PROJ-2-Branch", "url": "https://example.invalid/pull/11", "mergeable": "UNKNOWN"}
    monkeypatch.setattr(grove_mod, "gh_json", lambda args, cwd=None: ([merged], "") if args[:3] == ["pr", "list", "--base"] else (None, "?"))

    out = run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-4")
    assert 'ShortName TripSheetExportDrivers (from "Trip sheet export for the drivers")' in out
    assert "-b PROJ-4-TripSheetExportDrivers origin/PROJ-2-Branch   (base PROJ-2-Branch, from epic PROJ-1)" in out
    assert moved == [("PROJ-4", "In Progress")]
    brief = sb.home / ".grove" / "briefs" / "demo-PROJ-4-TripSheetExportDrivers.md"
    text = brief.read_text(encoding="utf-8")
    assert opened == [("demo", "PROJ-4-TripSheetExportDrivers", False, f"Read your brief at {brief} and follow it.")]
    assert "step PROJ-4 of epic PROJ-1" in text and "epic PROJ-1 (PDF processes)" in text
    assert "The integration branch is PROJ-2-Branch: your base" in text and "PROJ-3: PR #11" in text
    assert "getJiraIssue" in text and "/finish-ticket" in text and 'herdr workspace "PROJ-2-Branch (demo)"' in text
    assert "move PROJ-4 to In Progress" not in text  # grove moved it
    assert sb.git("config", "--get", "branch.PROJ-4-TripSheetExportDrivers.grove-base", cwd=repo) == "PROJ-2-Branch"

    # Again: it is started, so its workspace is focused instead; nothing new is made.
    opened.clear()
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-4", "Other")
    assert "PROJ-4 is started already" in out and opened == [("demo", "PROJ-4-TripSheetExportDrivers", True, None)]
    assert not (sb.dev / "demo" / "PROJ-4-Other").exists()

    # A step still waiting, started anyway, with --no-jira: its brief asks its claude to move it.
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--start", "PROJ-5", "Print", "--anyway", "--no-jira")
    assert "PROJ-5 waits on PROJ-6 (In Progress); started anyway" in out
    text = (sb.home / ".grove" / "briefs" / "demo-PROJ-5-Print.md").read_text(encoding="utf-8")
    assert "First: move PROJ-5 to In Progress" in text and "It waits on PROJ-6 (In Progress)" in text


# --- --add, --merge, --done, --sync-pr ----------------------------------------------
# What changes the plan. Jira's writes go to JiraWrites (nothing reaches a live Jira:
# jira_send, jira_get and jira_transition are its), gh's to GH (a scripted gh: the
# PR lists, each body, and the merge and edit it was asked for).

TRAILER = "\U0001F916 Generated with [Claude Code](https://claude.com/claude-code)"


class JiraWrites:
    """Jira's writes, on top of the Jira fake's epics: a created issue becomes a
    child of its parent, a Blocks link a blocked_by, a transition its status."""

    def __init__(self, jira, g, monkeypatch):
        self.jira = jira
        self.sent: list[tuple[str, str, str, dict | None]] = []   # (method, api, path, body)
        self.moved: list[tuple[str, str]] = []
        self.refuse: dict[str, str] = {}                          # path -> why it is refused
        self.next = 50
        self.links: dict[str, list[dict]] = {}
        monkeypatch.setattr(g, "jira_send", self.send)
        monkeypatch.setattr(g, "jira_get", self.get)
        monkeypatch.setattr(g, "jira_transition", self.transition)

    def child(self, key):
        return next((c for e in self.jira.epics.values() for c in e["children"] if c["key"] == key), None)

    def send(self, path, hdr, body=None, method="POST", api="api/3"):
        self.sent.append((method, api, path, body))
        if path in self.refuse:
            return None, self.refuse[path]
        if path == "issue":
            f = body["fields"]
            key = f"PROJ-{self.next}"
            self.next += 1
            self.jira.epics[f["parent"]["key"]]["children"].append(
                {"key": key, "summary": f["summary"], "status": "Backlog", "type": "Task", "blocked_by": [], "labels": f["labels"]})
            return {"id": "1", "key": key}, ""
        if path == "issueLink":   # inwardIssue blocks outwardIssue: outward "is blocked by" inward
            blocker, blocked = body["inwardIssue"]["key"], body["outwardIssue"]["key"]
            status = (self.child(blocker) or {}).get("status", "?")
            self.links.setdefault(blocked, []).append({"type": {"name": "Blocks", "inward": "is blocked by", "outward": "blocks"},
                                                       "inwardIssue": {"key": blocker, "fields": {"status": {"name": status}}}})
            if (c := self.child(blocked)):
                c["blocked_by"].append([blocker, status])
            return {}, ""
        if path == "issue/rank":
            return {}, ""
        raise AssertionError(f"JiraWrites: unexpected {method} {api}/{path}")

    def get(self, path, hdr, body=None):
        if path == "myself":
            return {"accountId": "acc-me", "displayName": "Me"}, ""
        if path.startswith("issue/") and path.endswith("?fields=issuelinks"):
            return {"fields": {"issuelinks": self.links.get(path[6:].split("?")[0], [])}}, ""
        raise AssertionError(f"JiraWrites: unexpected read {path}")

    def transition(self, key, target):
        self.moved.append((key, target))
        if (c := self.child(key)):
            c["status"] = target
        return True


@pytest.fixture
def writes(jira, grove_mod, monkeypatch):
    return JiraWrites(jira, grove_mod, monkeypatch)


def gh_pr(n, head, base, state="OPEN", draft=False, review="", mergeable="MERGEABLE", checks=("SUCCESS",)):
    return {"number": n, "title": head, "state": state, "isDraft": draft, "reviewDecision": review, "headRefName": head,
            "baseRefName": base, "url": f"https://example.invalid/pull/{n}", "mergeable": mergeable,
            "statusCheckRollup": [{"__typename": "CheckRun", "conclusion": c} for c in checks]}


class GH:
    """A scripted gh: the PRs of the heads (repo_prs), the PRs into the branch
    (gh pr list --base), each PR's body; gh pr merge and gh pr edit recorded, a
    merge landing (on_merge) and an edit kept as the body."""

    def __init__(self, g, monkeypatch):
        self.heads: dict[str, dict] = {}
        self.bodies: dict[str, str] = {}
        self.ran: list[list[str]] = []
        self.repos: list[str] = []  # each -R a call gave (a repo worked through a fork)
        self.merge_answer = (0, "")
        self.on_merge = None
        monkeypatch.setattr(g, "repo_prs", lambda repo, branches: ({b: self.heads[b] for b in branches if b in self.heads}, ""))
        monkeypatch.setattr(g, "gh_json", self.json)
        monkeypatch.setattr(g, "gh_run", self.run)
        monkeypatch.setattr(g, "herdr_state", lambda: (None, None, "faked"))

    def unrepo(self, args):
        """args without a -R <owner>/<name>, which is kept in self.repos (one per call that had one)."""
        if "-R" in args:
            i = args.index("-R")
            self.repos.append(args[i + 1])
            return args[:i] + args[i + 2:]
        return list(args)

    def json(self, args, cwd=None):
        args = self.unrepo(args)
        if args[:3] == ["pr", "list", "--base"]:
            return [p for p in self.heads.values() if p["baseRefName"] == args[3]], ""
        if args[:2] == ["pr", "view"]:
            return {"body": self.bodies.get(args[2], "")}, ""
        raise AssertionError(f"GH: unexpected gh {' '.join(args)}")

    def run(self, args, cwd=None, input=None):
        self.ran.append(list(args))
        args = self.unrepo(args)
        if args[:2] == ["pr", "merge"]:
            if self.merge_answer[0] == 0:
                pr = next(p for p in self.heads.values() if str(p["number"]) == args[2])
                pr["state"] = "MERGED"
                if self.on_merge:
                    self.on_merge()
            return self.merge_answer
        if args[:2] == ["pr", "edit"]:
            self.bodies[args[2]] = input
            return 0, ""
        raise AssertionError(f"GH: unexpected gh {' '.join(args)}")


@pytest.fixture
def gh(grove_mod, monkeypatch):
    return GH(grove_mod, monkeypatch)


def nodes_text(nodes) -> str:
    """ADF inline nodes as text, a card as [card <key>]."""
    return "".join(n["text"] if n["type"] == "text" else f"[card {n['attrs']['url'].rsplit('/', 1)[1]}]" for n in nodes)


def sections(doc) -> dict[str, list[str]]:
    """An ADF description as {heading: [each paragraph or bullet as text]}."""
    out, cur = {}, None
    for block in doc["content"]:
        if block["type"] == "heading":
            assert block["attrs"]["level"] == 2
            cur = block["content"][0]["text"]
            out[cur] = []
        elif block["type"] == "paragraph":
            out[cur].append(nodes_text(block["content"]))
        else:
            out[cur] += ["- " + nodes_text(i["content"][0]["content"]) for i in block["content"]]
    return out


def test_add_creates_the_step_in_jira_by_the_conventions(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    jira.epics["PROJ-1"]["labels"] = ["transport", "billing"]
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--add", "Trip sheet:  export to PDF ", "--after", "PROJ-3",
              "--why", "Drivers print the trip sheet (PROJ-4 makes it).",
              "--what", "- A PDF per trip\n- Linked from PROJ-4, see https://example.invalid/x.",
              "--done-when", "The PDF opens in Edge")
    (method, api, path, body), = [s for s in writes.sent if s[2] == "issue"]
    f = body["fields"]
    assert (f["project"], f["issuetype"], f["summary"], f["parent"]) == ({"key": "PROJ"}, {"name": "Task"}, "Trip sheet: export to PDF", {"key": "PROJ-1"})
    assert f["assignee"] == {"accountId": "acc-me"} and f["labels"] == ["transport", "billing"]
    doc = sections(f["description"])
    assert list(doc) == ["Why", "What", "Done when", "Builds on"]
    assert doc["Why"] == ["Drivers print the trip sheet ([card PROJ-4] makes it)."]
    assert doc["What"] == ["- A PDF per trip", "- Linked from [card PROJ-4], see https://example.invalid/x."]
    assert doc["Done when"] == ["- The PDF opens in Edge", "- Merged into PROJ-2-Branch."]
    assert doc["Builds on"] == ["- [card PROJ-3]: comes first; this step waits on it."]   # no space before the colon
    link = next(n for b in f["description"]["content"] if b["type"] == "bulletList" for i in b["content"]
                for n in i["content"][0]["content"] if n.get("marks"))
    assert link["marks"] == [{"type": "link", "attrs": {"href": "https://example.invalid/x"}}]  # the full stop is not the URL's
    # The Blocks link (PROJ-3 blocks it, read back that way round) and the rank right after PROJ-3.
    assert ("POST", "api/3", "issueLink", {"type": {"name": "Blocks"}, "inwardIssue": {"key": "PROJ-3"}, "outwardIssue": {"key": "PROJ-50"}}) in writes.sent
    assert ("PUT", "agile/1.0", "issue/rank", {"issues": ["PROJ-50"], "rankAfterIssue": "PROJ-3"}) in writes.sent
    assert "PROJ-50 created: Trip sheet: export to PDF" in out
    assert "a Task under PROJ-1, Backlog, assigned to you, labels transport, billing (PROJ-1's)" in out
    assert "PROJ-50 is blocked by PROJ-3 (a Blocks link)" in out and "ranked right after PROJ-3" in out
    assert "No open integration PR for PROJ-2-Branch yet" in out          # no PR: no Plan to write
    # The plan now has it, waiting on PROJ-3.
    rows = {ln.split()[0]: ln for ln in run(grove_mod, capsys, "epic", "PROJ-1").splitlines() if ln.startswith("PROJ-")}
    assert "Backlog" in rows["PROJ-50"] and "PROJ-3 (Done)" in rows["PROJ-50"]


def test_add_with_a_summary_only_is_the_template_and_labels_come_from_a_sibling(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    jira.epics["PROJ-1"]["children"][4]["labels"] = ["devsetup"]   # PROJ-6: the newest child carrying one
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--add", "Fuel card import", "--label", "fuel")
    f = next(s for s in writes.sent if s[2] == "issue")[3]["fields"]
    assert f["labels"] == ["devsetup", "fuel"] and "labels devsetup, fuel (PROJ-6's + --label)" in out
    assert sections(f["description"]) == {"Why": ["A step of [card PROJ-1]: PDF processes."], "What": ["- Fuel card import"],
                                          "Done when": ["- Merged into PROJ-2-Branch."]}
    assert [s[2] for s in writes.sent] == ["issue"]  # no --after: no link, no rank
    assert "last among PROJ-1's children" in out


def test_add_refuses_before_writing_anything(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    assert "--after PROJ-8: not a child of PROJ-1" in run(grove_mod, capsys, "epic", "PROJ-1", "--add", "X", "--after", "PROJ-8", ok=False)
    assert "neither PROJ-1 nor its children carry one: give --label" in run(grove_mod, capsys, "epic", "PROJ-1", "--add", "X", ok=False)
    assert "--add takes the step's summary" in run(grove_mod, capsys, "epic", "PROJ-1", "--add", "  ", "--label", "x", ok=False)
    assert "--after, --why: these describe the step --add creates" in run(grove_mod, capsys, "epic", "PROJ-1", "--after", "PROJ-3", "--why", "y", ok=False)
    assert "--add and --merge: one at a time" in run(grove_mod, capsys, "epic", "PROJ-1", "--add", "X", "--merge", "PROJ-4", ok=False)
    assert writes.sent == []
    writes.refuse["issue"] = "HTTP 400 (labels: bad)"
    assert "Jira would not create the step (HTTP 400 (labels: bad))" in run(grove_mod, capsys, "epic", "PROJ-1", "--add", "X", "--label", "x", ok=False)
    assert [s[2] for s in writes.sent] == ["issue"]  # that refused create alone
    grove_mod.jira_headers = lambda: None
    assert "--add works on PROJ-1's children in Jira: it needs JIRA_EMAIL" in run(grove_mod, capsys, "epic", "PROJ-1", "--add", "X", ok=False)


def step_in_flight(sb, gh, review="APPROVED", **pr):
    """PROJ-4's worktree, cut from the branch, one commit pushed, and its PR #12 into
    the branch; the integration PR #10, a draft, its body as the epic tab opened it.
    A merge on GitHub lands the step's commit on origin's branch (on_merge)."""
    sb.grove("new-ticket", "demo", "PROJ-4", "Trip", "--no-jira", "--base", "PROJ-2-Branch")
    wt = sb.dev / "demo" / "PROJ-4-Trip"
    sha = sb.commit(wt, {"trip.txt": "trip\n"}, "trip sheet")
    sb.git("push", "-q", "-u", "origin", "PROJ-4-Trip", cwd=wt)
    gh.heads = {"PROJ-2-Branch": gh_pr(10, "PROJ-2-Branch", "main", draft=True),
                "PROJ-4-Trip": gh_pr(12, "PROJ-4-Trip", "PROJ-2-Branch", review=review, **pr)}
    gh.bodies["10"] = "The integration branch of PROJ-1.\n\n" + TRAILER
    gh.on_merge = lambda: sb.git("push", "-q", "origin", "PROJ-4-Trip:PROJ-2-Branch", cwd=wt)
    return wt, sha


def test_merge_lands_the_step_pulls_the_branch_marks_it_done_and_syncs_the_plan(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    _, sha = step_in_flight(sb, gh)
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--merge", "PROJ-4")
    assert gh.ran[0] == ["pr", "merge", "12", "--merge"]                 # a merge commit, no --delete-branch
    assert sb.git("rev-parse", "HEAD", cwd=sb.dev / "demo" / "PROJ-2-Branch") == sha   # pulled in the epic's worktree
    assert writes.moved == [("PROJ-4", "Done")]
    for stage in ("1/4 merging #12 into PROJ-2-Branch", "2/4 pulling PROJ-2-Branch", "3/4 PROJ-4 -> Done", "4/4 the integration PR's Plan"):
        assert stage in out
    assert "PROJ-2-Branch pulled" in out and "#10's Plan updated: 2 of 4 steps done" in out
    assert "PROJ-4's worktree PROJ-4-Trip can go now that #12 is merged" in out
    body = gh.bodies["10"]
    assert body.startswith("The integration branch of PROJ-1.\n\n<!-- grove:plan")
    assert body.rstrip().endswith(TRAILER)   # the trailer stays last
    assert "- [x] [PROJ-4](https://jira.example.invalid/browse/PROJ-4) Trip sheet export for the drivers: Done, #12 merged" in body
    assert "- [ ] [PROJ-5](https://jira.example.invalid/browse/PROJ-5) Print: Backlog, waits on PROJ-6" in body
    assert "Each step merges into `PROJ-2-Branch` by its own PR; `PROJ-2-Branch` merges to `main` when the epic is ready." in body
    assert "This branch's own ticket: [PROJ-2](https://jira.example.invalid/browse/PROJ-2) The module (In Progress)" in body
    # Again: merged already, so the rest only, and the Plan is current.
    gh.ran.clear()
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--merge", "PROJ-4")
    assert "#12 is merged into PROJ-2-Branch already" in out and "PROJ-4 is Done already" in out and "#10's Plan is current" in out
    assert gh.ran == []


def test_merge_refuses_what_is_not_ready(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    step_in_flight(sb, gh, review="")
    pr = gh.heads["PROJ-4-Trip"]

    def refused(*extra):
        return run(grove_mod, capsys, "epic", "PROJ-1", "--merge", "PROJ-4", *extra, ok=False)
    assert "#12 is not approved yet: merge it anyway with --anyway" in refused()
    pr["statusCheckRollup"] = [{"__typename": "CheckRun", "conclusion": None}]
    pr["reviewDecision"] = "APPROVED"
    assert "#12's checks are still running" in refused()
    pr["statusCheckRollup"] = [{"__typename": "CheckRun", "conclusion": "FAILURE"}]
    assert "#12's checks are failing" in refused("--anyway")
    pr["statusCheckRollup"], pr["mergeable"] = [], "CONFLICTING"
    assert "#12 conflicts with its base" in refused("--anyway")
    pr["mergeable"], pr["reviewDecision"] = "MERGEABLE", "CHANGES_REQUESTED"
    assert "#12 has changes requested" in refused("--anyway")
    pr["reviewDecision"], pr["isDraft"] = "APPROVED", True
    assert "#12 is a draft" in refused("--anyway")
    pr["isDraft"], pr["baseRefName"] = False, "main"
    assert "PROJ-4's PR #12 goes to main, not PROJ-2-Branch" in refused()
    assert "PROJ-5 has no PR into PROJ-2-Branch" in run(grove_mod, capsys, "epic", "PROJ-1", "--merge", "PROJ-5", ok=False)
    assert "is the integration branch's own ticket" in run(grove_mod, capsys, "epic", "PROJ-1", "--merge", "PROJ-2", ok=False)
    assert "PROJ-8 is not a child of PROJ-1" in run(grove_mod, capsys, "epic", "PROJ-1", "--merge", "PROJ-8", ok=False)
    assert gh.ran == [] and writes.moved == []
    # GitHub's own refusal stops it before the pull and Jira.
    pr["baseRefName"] = "PROJ-2-Branch"
    gh.merge_answer = (1, "X Pull request is not mergeable: the base branch policy prohibits the merge.")
    assert "GitHub did not merge #12: X Pull request is not mergeable" in refused()
    assert writes.moved == []


def test_done_moves_a_step_with_no_pr_of_its_own(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    step_in_flight(sb, gh)
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--done", "PROJ-5")
    assert writes.moved == [("PROJ-5", "Done")] and "PROJ-5 -> Done (Jira only)" in out
    assert "- [x] [PROJ-5](https://jira.example.invalid/browse/PROJ-5) Print: Done" in gh.bodies["10"]
    assert "PROJ-4's PR #12 is open: --merge merges it" in run(grove_mod, capsys, "epic", "PROJ-1", "--done", "PROJ-4", ok=False)
    assert "PROJ-3 is Done already" in run(grove_mod, capsys, "epic", "PROJ-1", "--done", "PROJ-3")
    assert "is the integration branch's own ticket" in run(grove_mod, capsys, "epic", "PROJ-1", "--done", "PROJ-2", ok=False)
    assert writes.moved == [("PROJ-5", "Done")] and ["pr", "merge", "12", "--merge"] not in gh.ran


def test_sync_pr_writes_the_plan_once_and_keeps_the_rest_of_the_body(sb, repo, grove_mod, jira, writes, gh, capsys):
    plan_world(sb, jira)
    assert "PROJ-2-Branch has no PR yet" in run(grove_mod, capsys, "epic", "PROJ-1", "--sync-pr", ok=False)
    step_in_flight(sb, gh)
    sb.grove("new-quick", "demo", "Tweak", "--base", "PROJ-2-Branch")
    gh.heads["quick-Tweak"] = gh_pr(14, "quick-Tweak", "PROJ-2-Branch", state="MERGED")
    gh.bodies["10"] = "Intro.\n\n<!-- grove:plan: old -->\n## Plan\nstale\n<!-- /grove:plan -->\n\n## Notes\nkept"
    out = run(grove_mod, capsys, "epic", "PROJ-1", "--sync-pr")
    body = gh.bodies["10"]
    assert "#10's Plan updated: 1 of 4 steps done" in out
    assert body.startswith("Intro.\n\n<!-- grove:plan: grove epic --sync-pr rewrites this section -->\n## Plan\n")
    assert body.endswith("<!-- /grove:plan -->\n\n## Notes\nkept") and "stale" not in body and body.count("## Plan") == 1
    assert ("- [ ] [PROJ-4](https://jira.example.invalid/browse/PROJ-4) Trip sheet export for the drivers: "
            "Backlog, #12 open, approved") in body
    assert "- [x] [PROJ-3](https://jira.example.invalid/browse/PROJ-3) Drivers page: Done" in body
    assert "Follow-ups (quick changes cut from the branch): quick-Tweak #14 merged." in body
    assert "1 of 4 steps done." in body
    gh.ran.clear()
    assert "#10's Plan is current" in run(grove_mod, capsys, "epic", "PROJ-1", "--sync-pr") and gh.ran == []


def test_with_plan_places_the_section(grove_mod):
    g = grove_mod
    assert g.with_plan("", "S") == "S\n"
    assert g.with_plan("Body", "S") == "Body\n\nS\n"
    assert g.with_plan(TRAILER, "S") == "S\n\n" + TRAILER + "\n"
    assert g.with_plan(f"A\n{g.PLAN_START}\nold\n{g.PLAN_END}\nB", "S") == "A\nS\nB"
