"""The commands a grove user runs every day, as they behave today: exit codes,
the lines the skills and the user read, what reaches Jira, gh and herdr, and
the files written into a worktree. tests/contract/README.md says what this
pins and how a change to it is made.

Exit codes: 0 done, 1 refused (a Fail: nothing was changed), 2 a usage error
(argparse).
"""
from __future__ import annotations

import json

from userspace import Contract, cells, cs, table  # noqa: F401

PY_NODE = {"pyproject.toml": "[project]\nname = 'demo'\nversion = '0'\nrequires-python = '>=3.9'\n",
           "package.json": '{"name": "demo"}', "package-lock.json": "{}", ".gitignore": ".venv\n.env\nnode_modules\n"}


def lines(text: str) -> list[str]:
    return [x.rstrip() for x in text.splitlines()]


def jira_repo(cs: Contract, **issues):
    base = cs.add_repo("demo", files=PY_NODE)
    (base / ".env").write_text("SECRET=fake\n", encoding="utf-8")
    cs.jira_on(**issues)
    return base


# --- new-ticket ---------------------------------------------------------------

def test_new_ticket_jira(cs):
    """A Jira ticket: the worktree and branch PROJ-123-ShortName cut from main,
    .env copied, npm ci run, the ticket moved to the pack's start status, and
    the path on a line of its own (the skill reports it)."""
    jira_repo(cs, **{"PROJ-123": {"summary": "Login page", "status": "To Do"}})
    r = cs.grove("new-ticket", "demo", "PROJ-123", "Login")
    out = lines(cs.plain(r.out))
    wt = cs.dev / "demo" / "PROJ-123-Login"
    assert "2/5 git worktree add <root>/dev/demo/PROJ-123-Login -b PROJ-123-Login main" in out
    assert "4/5 Jira -> In Progress" in out and "  PROJ-123 -> In Progress" in out
    assert "  <root>/dev/demo/PROJ-123-Login" in out
    assert out[-3:-1] == ["  <root>/dev/demo/PROJ-123-Login", "  Open a dedicated agent tab in that folder and run claude there."]
    assert cs.jira_state()["issues"]["PROJ-123"]["status"] == "In Progress"
    assert cs.git("branch", "--show-current", cwd=wt) == "PROJ-123-Login"
    # Files written into the worktree: .env copied from main (and nothing else untracked); npm ci for a lockfile.
    assert (wt / ".env").read_text(encoding="utf-8") == "SECRET=fake\n"
    assert cs.git("status", "--porcelain", "--ignored", cwd=wt).splitlines() == ["!! .env"]
    assert cs.calls("npm") == ["ci --no-fund --no-audit"]


def test_new_ticket_no_jira(cs):
    """--no-jira (the skills' call: they move the ticket through the MCP): Jira is never reached."""
    jira_repo(cs, **{"PROJ-7": {"summary": "x", "status": "To Do"}})
    r = cs.grove("new-ticket", "demo", "PROJ-7", "Seven", "--no-jira")
    assert "4/5 Jira -> In Progress\n  skipped (--no-jira)" in r.out
    assert cs.jira_calls() == [] and cs.jira_state()["issues"]["PROJ-7"]["status"] == "To Do"


def test_new_ticket_without_jira_token(cs):
    """No JIRA_EMAIL / JIRA_API_TOKEN: the worktree is made, and grove says how to move the ticket by hand."""
    cs.add_repo("demo")
    r = cs.grove("new-ticket", "demo", "PROJ-8", "Eight")
    assert "Jira not moved (JIRA_EMAIL / JIRA_API_TOKEN not set" in r.out
    assert "https://jira.example.invalid/browse/PROJ-8" in r.out
    assert (cs.dev / "demo" / "PROJ-8-Eight").is_dir()


def test_new_ticket_github_issue(cs):
    """A GitHub-tracked repo: GH-12 (or #12), the ShortName made from the issue title and printed."""
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"}, defaultChange="quick", directPush=True)
    cs.set_issue(12, title="Fix the login button colour")
    r = cs.grove("new-ticket", "tool", "GH-12")
    out = lines(cs.plain(r.out))
    assert out[0] == 'ShortName FixLoginButtonColour (from "Fix the login button colour")'
    assert "  #12 Fix the login button colour  (https://github.com/acme/tool/issues/12)" in out
    assert "  <root>/dev/tool/GH-12-FixLoginButtonColour" in out
    assert any(c.startswith("issue view 12 -R acme/tool") for c in cs.gh_calls())


def test_new_ticket_closed_issue_refused(cs):
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"})
    cs.set_issue(3, state="CLOSED")
    r = cs.grove("new-ticket", "tool", "#3", "Old", ok=False)
    assert "closed" in r.err.lower()
    assert not (cs.dev / "tool" / "GH-3-Old").exists()


def test_new_ticket_refusals(cs):
    """Refused with exit 1 and nothing made: a key from the wrong tracker, an existing worktree, a dirty base clone."""
    base = cs.add_repo("demo")
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"})
    cs.add_repo("notes", tracker=None, defaultChange="quick")
    r = cs.grove("new-ticket", "demo", "GH-12", ok=False)
    assert "demo's tickets are PROJ-XXXX" in r.err
    r = cs.grove("new-ticket", "tool", "PROJ-5", "X", ok=False)
    assert "tool's tickets are GitHub issues of acme/tool" in r.err
    cs.grove("new-ticket", "notes", "PROJ-5", "X", ok=False)
    cs.grove("new-ticket", "demo", "PROJ-1", "One", "--no-jira")
    r = cs.grove("new-ticket", "demo", "PROJ-1", "One", "--no-jira", ok=False)
    assert "already exists" in r.err
    (base / "stray.txt").write_text("x", encoding="utf-8")
    r = cs.grove("new-ticket", "demo", "PROJ-2", "Two", "--no-jira", ok=False)
    assert "has uncommitted changes. Base clones are never edited" in r.err
    assert sorted(p.name for p in (cs.dev / "demo").iterdir()) == ["PROJ-1-One", "main"]


def test_new_ticket_base(cs):
    """--base cuts from an integration branch, printed "(base <branch>)", recorded as branch.<b>.grove-base."""
    base = cs.add_repo("demo")
    cs.git("push", "-q", "origin", "main:PROJ-900-Epic", cwd=base)
    r = cs.grove("new-ticket", "demo", "PROJ-901", "Step", "--no-jira", "--base", "PROJ-900-Epic")
    assert "(base PROJ-900-Epic)" in r.out
    assert cs.git("config", "branch.PROJ-901-Step.grove-base", cwd=base) == "PROJ-900-Epic"
    r = cs.grove("new-quick", "demo", "Nope", "--base", "nope", ok=False)
    assert "No branch nope on origin" in r.err


def test_usage_errors_exit_2(cs):
    assert cs.grove("bogus", ok=None).code == 2
    assert cs.grove("new-ticket", ok=None).code == 2
    assert cs.grove("remove", "--bogus", ok=None).code == 2


# --- new-quick, publish ---------------------------------------------------------

def test_new_quick_and_publish(cs):
    """A quick change: quick-ShortName, no tracker step; in a directPush repo
    publish rebases, pushes it straight to main and pulls main."""
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"}, defaultChange="quick", directPush=True)
    r = cs.grove("new-quick", "tool", "Typo")
    out = lines(cs.plain(r.out))
    assert "2/4 git worktree add <root>/dev/tool/quick-Typo -b quick-Typo main" in out
    assert "  <root>/dev/tool/quick-Typo" in out
    assert any("grove remove tool quick-Typo" in x for x in out)
    wt = cs.dev / "tool" / "quick-Typo"
    sha = cs.commit(wt, {"README.md": "# tool, fixed\n"}, "fix a typo")
    r = cs.grove("publish", "tool", "quick-Typo")
    assert cs.git("rev-parse", "main", cwd=cs.dev / "tool" / "main") == sha
    assert cs.git("rev-parse", "main", cwd=cs.origin / "tool.git") == sha
    cs.grove("publish-quick", "tool", "Typo")  # the older spelling: nothing left to push
    r = cs.grove("remove", "tool", "quick-Typo")
    assert not wt.exists() and "quick-Typo" not in cs.branches(cs.dev / "tool" / "main")


def test_publish_refused_without_direct_push(cs):
    cs.add_repo("demo")
    cs.grove("new-quick", "demo", "Nope")
    r = cs.grove("publish", "demo", "quick-Nope", ok=False)
    assert "directPush" in r.err


# --- remove ---------------------------------------------------------------------

def test_remove_merged_ticket_moves_jira_to_done(cs):
    base = jira_repo(cs, **{"PROJ-5": {"summary": "Five", "status": "Awaiting Review"}})
    cs.grove("new-ticket", "demo", "PROJ-5", "Five", "--no-jira")
    wt = cs.dev / "demo" / "PROJ-5-Five"
    cs.commit(wt, {"five.txt": "5"}, "five")
    cs.git("push", "-q", "origin", "HEAD:main", cwd=wt)  # merged
    r = cs.grove("remove", "demo", "PROJ-5-Five")
    out = lines(cs.plain(r.out))
    assert out[:2] == ["1/4 git worktree remove <root>/dev/demo/PROJ-5-Five", "2/4 delete local branch PROJ-5-Five"]
    assert "4/4 Jira -> Done" in out and "  PROJ-5 -> Done" in out
    assert cs.jira_state()["issues"]["PROJ-5"]["status"] == "Done"
    assert not wt.exists() and cs.branches(base) == ["main"]
    assert (base / "five.txt").exists()  # main pulled


def test_remove_refuses_unmerged_and_keeps_everything(cs):
    base = cs.add_repo("demo")
    cs.grove("new-ticket", "demo", "PROJ-6", "Six", "--no-jira")
    wt = cs.dev / "demo" / "PROJ-6-Six"
    cs.commit(wt, {"six.txt": "6"})
    r = cs.grove("remove", "demo", "PROJ-6-Six", "--no-jira", ok=False)
    assert "does not look merged" in r.err and "--force" in r.err
    assert wt.is_dir() and "PROJ-6-Six" in cs.branches(base)
    cs.grove("remove", "demo", "PROJ-6-Six", "--no-jira", "--force")
    assert not wt.exists()


def test_remove_older_names(cs):
    """remove-ticket, remove-quick, remove-review: the older names, still accepted."""
    cs.add_repo("demo")
    cs.grove("new-ticket", "demo", "PROJ-1", "A", "--no-jira")
    cs.grove("new-quick", "demo", "B")
    cs.grove("remove-ticket", "demo", "PROJ-1", "--no-jira")  # the key, as the old skill passed it
    cs.grove("remove-quick", "demo", "B")
    assert sorted(p.name for p in (cs.dev / "demo").iterdir()) == ["main"]


# --- new-review -------------------------------------------------------------------

def test_new_review_and_remove(cs):
    """A review checkout: review-PR<N>, detached at the PR's head, no local
    branch; again after a push, it moves; remove needs no merge and moves no tracker."""
    base = jira_repo(cs)
    sha = cs.push_pr("demo", 401, {"f.txt": "x"}, title="Add f")
    r = cs.grove("new-review", "demo", "401")
    out = lines(cs.plain(r.out))
    wt = cs.dev / "demo" / "review-PR401"
    assert "  <root>/dev/demo/review-PR401" in out
    assert "  PR #401 (open): Add f  https://example.invalid/pull/401" in out
    assert cs.git("rev-parse", "HEAD", cwd=wt) == sha and cs.git("branch", "--show-current", cwd=wt) == ""
    assert cs.branches(base) == ["main"]
    sha2 = cs.push_pr("demo", 401, {"g.txt": "y"}, title="Add f")
    cs.grove("new-review", "demo", "401")
    assert cs.git("rev-parse", "HEAD", cwd=wt) == sha2
    cs.grove("remove", "demo", "review-PR401")
    assert not wt.exists() and cs.jira_calls() == []
    cs.grove("new-review", "demo", "402", ok=False)  # no such PR


# --- tickets, holders, deps, policy, setup status ---------------------------------------

def test_tickets(cs):
    cs.add_repo("demo")
    cs.grove("new-ticket", "demo", "PROJ-1", "A", "--no-jira")
    out = lines(cs.plain(cs.grove("tickets").out))
    assert out[0] == "== demo"
    assert any(x.startswith("<root>/dev/demo/PROJ-1-A ") and x.endswith("[PROJ-1-A]") for x in out)
    assert lines(cs.plain(cs.grove("tickets", "demo").out))[0] == "== demo"


def test_holders_and_deps(cs):
    cs.add_repo("demo", files=PY_NODE)
    cs.grove("new-ticket", "demo", "PROJ-1", "A", "--no-jira")
    wt = cs.dev / "demo" / "PROJ-1-A"
    r = cs.grove("holders", str(wt))
    assert cs.plain(r.out).strip() == "Nothing holds <root>/dev/demo/PROJ-1-A."
    r = cs.grove("deps", "demo", "PROJ-1-A")
    assert cs.plain(r.out).splitlines()[-1] == "<root>/dev/demo/PROJ-1-A's dependencies are in place."
    r = cs.grove("deps", cwd=wt)  # inside the worktree, no arguments
    assert r.code == 0


def test_policy(cs):
    """grove policy's table and the pack's Jira block: the skills read the site,
    the cloudId, the MCP prefix and each status's name from it."""
    cs.add_repo("demo")
    cs.add_repo("tool", tracker={"type": "github", "repo": "acme/tool"}, defaultChange="quick", directPush=True)
    text = cs.plain(cs.grove("policy", "demo").out)
    out = lines(text)
    want = {"REPO": "demo", "FROM": "repos.json", "SCOPE": "work", "TRACKER": "jira:PROJ", "DEFAULT": "ticket",
            "DIRECTPUSH": "false", "PROTECTED": "false", "AUTOREVIEW": "false", "TICKETSFOLDER": "-"}
    assert cells(table(text)[0], want) == want  # these columns, by name: more may be added
    assert "  site     jira.example.invalid" in out
    assert "  cloudId  00000000-0000-4000-8000-000000000000" in out
    assert "  MCP      mcp__jira__*" in out
    assert '  statuses start "In Progress", review "Awaiting Review", done "Done", declined "Declined"' in out
    rows = {r["REPO"]: r for r in table(cs.grove("policy").out)}
    want = {"FROM": "repos.json", "SCOPE": "work", "TRACKER": "github:acme/tool", "DEFAULT": "quick", "DIRECTPUSH": "true"}
    assert cells(rows["tool"], want) == want


def test_policy_set_writes_repos_local(cs):
    """grove policy <repo> --set key=value: this developer's own entry, in repos.local.json."""
    cs.add_repo("demo")
    cs.grove("policy", "demo", "--set", "directPush=true")
    local = json.loads((cs.tool / "repos.local.json").read_text(encoding="utf-8"))
    entry = next(r for r in local["repos"] if r["name"] == "demo")
    assert entry["directPush"] is True
    assert table(cs.grove("policy", "demo").out)[0]["DIRECTPUSH"] == "true"


def test_setup_status_writes_nothing(cs):
    cs.add_repo("demo")
    before = sorted(str(p) for p in cs.home.rglob("*"))
    r = cs.grove("setup", "status")
    assert "Managed files" in r.out and "Global git config" in r.out and "Repos" in r.out
    assert sorted(str(p) for p in cs.home.rglob("*")) == before


# --- board -------------------------------------------------------------------------

def test_board_text(cs):
    """grove board: one row per worktree, with its Jira status and summary."""
    jira_repo(cs, **{"PROJ-1": {"summary": "Login page", "status": "To Do"}})
    cs.grove("new-ticket", "demo", "PROJ-1", "Login")
    want = {"REPO": "demo", "WORKTREE": "PROJ-1-Login", "HERDR": "-", "AGENT": "-", "TICKET / PR": "In Progress",
            "SUMMARY": "Login page"}
    assert cells(table(cs.grove("board").out)[0], want) == want


# --- herdr --------------------------------------------------------------------------

def test_inside_herdr_new_ticket_open_close_remove(cs):
    """Inside herdr: new-ticket opens a workspace labelled "<folder> (<repo>)"
    and starts claude there, open switches to it, close closes it, and remove
    closes it before removing the worktree."""
    cs.add_repo("demo")
    cs.herdr_on()
    r = cs.grove("new-quick", "demo", "Herd")
    out = lines(r.out)
    assert '4/5 herdr workspace "quick-Herd (demo)", claude' in out
    assert "  opened workspace w1" in out and "  claude started there (agent quick-herd)" in out
    assert "  Its agent tab is the herdr workspace above." in out
    calls = cs.herdr_calls()
    assert any(c.startswith("workspace create --cwd ") and "--label quick-Herd (demo) --no-focus" in c for c in calls)
    assert any(c.startswith("agent start quick-herd --kind claude --pane w1:p1") for c in calls)
    r = cs.grove("open", "demo", "quick-Herd")
    assert "switched to workspace w1" in r.out
    cs.grove("close", "demo", "quick-Herd")
    assert cs.herdr_state()["workspaces"] == []
    cs.grove("open", "demo", "quick-Herd")  # opens a new one
    assert [w["label"] for w in cs.herdr_state()["workspaces"]] == ["quick-Herd (demo)"]
    r = cs.grove("remove", "demo", "quick-Herd")
    assert any(c.startswith("workspace close w") for c in cs.herdr_calls())
    assert cs.herdr_state()["workspaces"] == [] and not (cs.dev / "demo" / "quick-Herd").exists()


def test_remove_inside_herdr_refuses_while_the_agent_works(cs):
    cs.add_repo("demo")
    cs.herdr_on(agent_status="working")
    cs.grove("new-quick", "demo", "Busy")
    r = cs.grove("remove", "demo", "quick-Busy", ok=False)
    assert "--close-holders" in r.err
    assert (cs.dev / "demo" / "quick-Busy").is_dir()
    cs.grove("remove", "demo", "quick-Busy", "--close-holders")
    assert not (cs.dev / "demo" / "quick-Busy").exists()


def test_open_and_close_outside_herdr_refused(cs):
    cs.add_repo("demo")
    assert "works inside herdr only" in cs.grove("open", ok=False).err
    assert "works inside herdr only" in cs.grove("close", ok=False).err


def test_board_reads_herdr_from_outside(cs):
    """board reads herdr's state from any shell while its server runs."""
    cs.add_repo("demo")
    cs.herdr_on()
    cs.grove("new-quick", "demo", "Seen")
    cs.herdr_on(inside=False, **{k: v for k, v in cs.herdr_state().items() if k != "running"})
    for k in ("HERDR_ENV", "HERDR_WORKSPACE_ID", "HERDR_PANE_ID"):
        cs.env.pop(k)
    want = {"REPO": "demo", "WORKTREE": "quick-Seen", "HERDR": "w1", "AGENT": "idle"}
    assert cells(table(cs.grove("board").out)[0], want) == want
