"""grove tui's actions, driven by Textual's pilot: new work (existing ticket,
new ticket, quick change, review), Enter, finish, remove and the repos screen.

Every change it makes is a grove subprocess: here run_blocking is replaced by a
recorder, so each test checks the exact grove command the dialogs led to, and
nothing runs. The board's world is data (fake_board); herdr, gh and Jira are
faked as in test_board; the hand-offs to claude are the herdr calls that type
into a pane.
"""
from __future__ import annotations

import asyncio
import json
import sys

import pytest

from conftest import CHECKOUT, until  # noqa: F401 (until: the other TUI tests import it from here)
from fake_board import World, fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)

sys.path.insert(0, str(CHECKOUT))
import grove_tui  # noqa: E402


class Ran:
    """Stands in for GroveTui.run_blocking: records each command, answers exit 0 (or out's code)."""

    def __init__(self, g):
        self.g, self.argv, self.answers = g, [], {}

    def __call__(self, argv, title):
        args = argv[2:] if argv[:2] == grove_tui.grove_argv(self.g, [])[:2] else argv
        self.argv.append(args)
        return self.answers.get(tuple(args), (0, ""))


async def pick(app, pilot, value):
    await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), f"a choice for {value}")
    screen = app.screen
    values = [o[0] for o in screen.options]
    assert value in values, f"{value} not among {values}"
    screen.query_one(grove_tui.OptionList).highlighted = values.index(value)
    await pilot.press("enter")
    await until(pilot, lambda: app.screen is not screen)


async def type_in(app, pilot, text):
    await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), f"a question for {text}")
    screen = app.screen
    screen.query_one(grove_tui.Input).value = text
    await pilot.press("enter")
    await until(pilot, lambda: app.screen is not screen)


async def write(app, pilot, text):
    await until(pilot, lambda: isinstance(app.screen, grove_tui.Write), "a text box")
    screen = app.screen
    screen.query_one(grove_tui.TextArea).text = text
    screen.query_one("#done" if text else "#skip").focus()
    await pilot.press("enter")
    await until(pilot, lambda: app.screen is not screen)


async def confirm(app, pilot, yes=True):
    await until(pilot, lambda: isinstance(app.screen, grove_tui.Confirm), "a confirmation")
    screen = app.screen
    seen = "\n".join(screen.lines)
    await pilot.press("y" if yes else "n")
    await until(pilot, lambda: app.screen is not screen)
    return seen


def drive(g, steps, start="board", size=(140, 50)):
    """The app with its grove runs recorded; each step(app, pilot) after the first full read."""
    ran = Ran(g)

    async def go():
        app = grove_tui.GroveTui(g, start=start)
        app.run_blocking = ran
        async with app.run_test(size=size) as pilot:
            await until(pilot, lambda: "remote" in app.board.when, "the first read", seconds=120)
            if start == "board":
                await until(pilot, lambda: bool(app.shown), "the board's rows")
            await pilot.pause(0.1)
            for step in steps:
                await step(app, pilot)
    asyncio.run(go())
    return ran


def select(app, folder):
    table = app.board_screen.query_one(grove_tui.DataTable)
    keys = [k for k, _ in app.shown]
    table.move_cursor(row=next(i for i, k in enumerate(keys) if k.endswith(folder)))


@pytest.fixture
def herdr_env(monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")


def typed(fakes) -> list[tuple]:
    """What was typed into panes: (pane, text)."""
    return [(c[3], c[4]) for c in fakes.calls if c[:3] == ("herdr", "pane", "send-text")]


# --- new work ------------------------------------------------------------------------

def test_new_quick_change_with_a_brief(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "quick")
        await type_in(app, pilot, "Fix-Typo")
        await pick(app, pilot, "main")
        await write(app, pilot, "Fix the typo in README.")
        seen["confirm"] = await confirm(app, pilot)
        # grove new-quick opened the workspace (faked here): its claude, idle, gets the brief.
        fakes.workspaces.append({"workspace_id": "w20", "label": "quick-Fix-Typo (demo)"})
        fakes.panes.append({"pane_id": "w20:p1", "workspace_id": "w20", "tab_id": "w20:t1", "agent": "claude",
                            "agent_status": "idle", "cwd": str(sb.dev / "demo" / "quick-Fix-Typo")})
        await until(pilot, lambda: typed(fakes), "the brief typed in")

    ran = drive(grove_mod, [go])
    assert ["new-quick", "demo", "Fix-Typo"] in ran.argv
    assert "branch quick-Fix-Typo from main" in seen["confirm"] and "quick-Fix-Typo (demo)" in seen["confirm"]
    brief = grove_mod.STATE_DIR / "briefs" / "demo-quick-Fix-Typo.md"
    assert "Fix the typo in README." in brief.read_text(encoding="utf-8")
    assert typed(fakes) == [("w20:p1", f"Read your brief at {brief} and follow it.")]
    assert ("herdr", "pane", "send-keys", "w20:p1", "Enter") in fakes.calls


def test_existing_ticket_on_an_integration_branch(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    fakes.jira["PROJ-42"] = ("Selected for Action", "Export deliveries to CSV")
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "ticket")
        await type_in(app, pilot, "PROJ-42")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask))
        seen["short"] = app.screen.query_one(grove_tui.Input).value  # suggested from the Jira summary
        await type_in(app, pilot, seen["short"])
        await pick(app, pilot, "quick-Integration")
        await write(app, pilot, "")
        seen["confirm"] = await confirm(app, pilot)

    ran = drive(grove_mod, [go])
    assert seen["short"] == "ExportDeliveriesCSV"
    assert ["new-ticket", "demo", "PROJ-42", "ExportDeliveriesCSV", "--base", "quick-Integration"] in ran.argv
    assert "Moves PROJ-42 to In Progress." in seen["confirm"]
    assert not typed(fakes)  # no brief, and the token moved the ticket: nothing to hand over


def test_existing_ticket_without_a_token_asks_its_claude_to_move_it(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "ticket")
        await type_in(app, pilot, "PROJ-43")
        await type_in(app, pilot, "Thing")
        await pick(app, pilot, "main")
        await write(app, pilot, "")
        seen["confirm"] = await confirm(app, pilot)
        fakes.workspaces.append({"workspace_id": "w21", "label": "PROJ-43-Thing (demo)"})
        fakes.panes.append({"pane_id": "w21:p1", "workspace_id": "w21", "tab_id": "w21:t1", "agent": "claude",
                            "agent_status": "idle", "cwd": str(sb.dev / "demo" / "PROJ-43-Thing")})
        await until(pilot, lambda: typed(fakes), "the brief typed in")

    ran = drive(grove_mod, [go])
    assert ["new-ticket", "demo", "PROJ-43", "Thing"] in ran.argv
    assert "through the Jira MCP" in seen["confirm"]
    brief = (grove_mod.STATE_DIR / "briefs" / "demo-PROJ-43-Thing.md").read_text(encoding="utf-8")
    assert "Move PROJ-43 to In Progress through the Jira MCP (its tools mcp__jira__*, cloudId " in brief and "wait for me" in brief


def test_no_code_ticket_is_asked_for_in_a_repo_with_a_tickets_folder(sb, grove_mod, fakes, herdr_env, monkeypatch):
    """A repo whose policy names a ticketsFolder asks code or no-code; a no-code
    ticket is grove new-ticket --no-code, your words passed as --note, and grove
    (not the TUI) briefs its claude."""
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    sb.repos[0]["ticketsFolder"] = "tickets"
    sb.save_repos()
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "ticket")
        await type_in(app, pilot, "PROJ-44")
        await type_in(app, pilot, "Dns")
        await pick(app, pilot, "no-code")
        await pick(app, pilot, "main")
        await write(app, pilot, "Check SPF first.")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: app.run_blocking.argv, "grove new-ticket run")

    ran = drive(grove_mod, [go])
    assert ran.argv == [["new-ticket", "demo", "PROJ-44", "Dns", "--no-code", "--note", "Check SPF first."]]
    assert "A no-code ticket: writes tickets/PROJ-44-Dns/README.md" in seen["confirm"]
    assert not typed(fakes)


def test_new_ticket_goes_to_the_launcher(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    fakes.panes.append({"pane_id": "w8:p1", "workspace_id": "w8", "tab_id": "w8:t1", "agent": "claude",
                        "agent_status": "done", "cwd": str(sb.dev)})

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "new-ticket")
        await type_in(app, pilot, "Billing: read the orders")
        await write(app, pilot, "The audit needs the orders.")
        await pick(app, pilot, "yes")
        await pick(app, pilot, "main")
        await write(app, pilot, "Start with the order reader.")
        await confirm(app, pilot)
        await until(pilot, lambda: typed(fakes), "the launcher's brief")

    ran = drive(grove_mod, [go])
    assert not ran.argv  # grove itself makes nothing: the launcher's claude creates the ticket, then starts it
    (pane, text), = typed(fakes)
    assert pane == "w8:p1" and text.startswith("Read your brief at ")
    brief = text[len("Read your brief at "):-len(" and follow it.")]
    body = open(brief, encoding="utf-8").read()
    assert "Summary: Billing: read the orders" in body and "parent epic PROJ-900" in body
    assert "The audit needs the orders." in body and "/start-ticket" in body
    work = next(p for p in (grove_mod.STATE_DIR / "briefs").glob("work-demo-*.md"))
    assert "Start with the order reader." in work.read_text(encoding="utf-8") and str(work) in body


def test_new_ticket_opens_a_launcher_when_none_is_open(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "new-ticket")
        await type_in(app, pilot, "Something new")
        await write(app, pilot, "")
        await pick(app, pilot, "no")
        await pick(app, pilot, "main")
        await write(app, pilot, "")
        await confirm(app, pilot)
        await until(pilot, lambda: typed(fakes), "the launcher's brief")

    drive(grove_mod, [go])
    launcher = next(w for w in fakes.workspaces if w["label"] == "launcher")
    assert ("herdr", "workspace", "create", "--cwd", str(grove_mod.DEV_ROOT), "--label", "launcher", "--no-focus") in fakes.calls
    assert typed(fakes)[0][0] == f"{launcher['workspace_id']}:p1"


def test_review_lists_open_prs_asked_of_me_first(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    lists = {"--json number,title,author,isDraft": [{"number": 30, "title": "Other", "author": {"login": "sam"}, "isDraft": False},
                                                    {"number": 31, "title": "Mine to review", "author": {"login": "kim"}, "isDraft": False}],
             "review-requested:@me": [{"number": 31}]}
    real = fakes.gh_json

    def gh_json(args, cwd=None):
        if args[:2] == ["pr", "list"] and "--search" in args:
            return lists["review-requested:@me"], ""
        if args[:2] == ["pr", "list"] and "author" in args[-1]:
            return lists["--json number,title,author,isDraft"], ""
        return real(args, cwd)
    grove_mod.gh_json = gh_json
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "demo")
        await pick(app, pilot, "review")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose))
        seen["order"] = [o[0] for o in app.screen.options]
        await pick(app, pilot, "31")
        await write(app, pilot, "")
        await confirm(app, pilot)

    ran = drive(grove_mod, [go])
    assert seen["order"][:2] == ["31", "30"]
    assert ["new-review", "demo", "31"] in ran.argv


def test_a_repo_without_a_tracker_offers_no_tickets(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch).repo("tools", tracker=None, defaultChange="quick")
    seen = {}

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "tools")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose))
        seen["kinds"] = [o[0] for o in app.screen.options]
        await pilot.press("escape")

    drive(grove_mod, [go])
    assert seen["kinds"] == ["quick", "review"]


def test_add_a_new_repo_from_the_new_work_picker(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await pilot.press("n")
        await pick(app, pilot, "+add")
        await type_in(app, pilot, "mine")
        await type_in(app, pilot, "https://example.invalid/mine.git")
        await pick(app, pilot, "github:acme/mine")
        await pick(app, pilot, "quick")
        await pick(app, pilot, "true")
        await pick(app, pilot, "personal")
        await pick(app, pilot, "local")
        await confirm(app, pilot)
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "the kind of work, once it is added")
        await pilot.press("escape")

    ran = drive(grove_mod, [go])
    assert ["add-repo", "mine", "https://example.invalid/mine.git", "--scope", "personal", "--tracker", "github:acme/mine",
            "--default-change", "quick", "--direct-push"] in ran.argv


# --- the row's actions ------------------------------------------------------------------

def test_enter_switches_to_the_workspace_or_opens_one(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await until(pilot, lambda: any(k.endswith("PROJ-9-Feature") for k, _ in app.shown), "the PROJ-9 row")
        select(app, "PROJ-9-Feature")
        await pilot.press("enter")
        await until(pilot, lambda: ("herdr", "workspace", "focus", "w1") in fakes.calls, "the switch")
        await until(pilot, lambda: any(k.endswith("quick-Integration") for k, _ in app.shown), "the quick row")
        select(app, "quick-Integration")
        await pilot.press("enter")
        await confirm(app, pilot)

    ran = drive(grove_mod, [go])
    assert ["open", "demo", "quick-Integration"] in ran.argv


def test_finish_types_finish_ticket_into_an_idle_claude_only(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")  # its claude is working: refused
        await pilot.press("f")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, grove_tui.Confirm) and not typed(fakes)
        fakes.panes[0]["agent_status"] = "idle"
        await pilot.press("f")
        await confirm(app, pilot)
        await until(pilot, lambda: typed(fakes), "/finish-ticket typed in")

    drive(grove_mod, [go])
    assert typed(fakes) == [("p1", "/finish-ticket")]


def test_remove_only_merged_and_clean_then_jira_done_by_the_launcher(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: None)
    fakes.pr_lists["demo"] = [
        {"number": 10, "title": "Feature", "state": "MERGED", "isDraft": False, "headRefName": "PROJ-9-Feature", "baseRefName": "quick-Integration"},
        {"number": 11, "title": "Plain", "state": "OPEN", "isDraft": False, "headRefName": "quick-Plain", "baseRefName": "main"}]
    fakes.panes[0]["agent_status"] = "idle"
    fakes.panes.append({"pane_id": "w8:p1", "workspace_id": "w8", "tab_id": "w8:t1", "agent": "claude", "agent_status": "idle", "cwd": str(sb.dev)})
    seen = {}

    async def go(app, pilot):
        select(app, "quick-Plain")  # PR open: refused, nothing asked
        await pilot.press("x")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, grove_tui.Confirm)
        select(app, "PROJ-9-Feature")
        await pilot.press("x")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: typed(fakes), "the launcher's brief")

    ran = drive(grove_mod, [go])
    assert ran.argv == [["remove", "demo", "PROJ-9-Feature"]]
    assert "Moves PROJ-9 to Done: by the launcher's claude" in seen["confirm"]
    (pane, text), = typed(fakes)
    assert pane == "w8:p1"
    assert "Move PROJ-9 to Done" in open(text[len("Read your brief at "):-len(" and follow it.")], encoding="utf-8").read()


def test_remove_held_open_asks_before_closing_holders(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        app.run_blocking.answers[("remove", "demo", "review-PR7")] = (1, "review-PR7 is held open by:\n  claude (pid 1)\n"
                                                                        "Close them first, or re-run with --close-holders.\n")
        select(app, "review-PR7")
        await pilot.press("x")
        await confirm(app, pilot)
        await confirm(app, pilot)

    ran = drive(grove_mod, [go])
    assert ran.argv == [["remove", "demo", "review-PR7"], ["remove", "demo", "review-PR7", "--close-holders"]]


def test_removable_says_why_not(grove_mod, tmp_path):
    row = {"elsewhere": False, "kind": "ticket", "pending": False, "pr": {"number": 3, "state": "OPEN"}, "git": {"dirty": 0},
           "path": tmp_path / "PROJ-1-X"}
    assert "is open, not merged" in grove_tui.removable(row, True)
    assert "not read yet" in grove_tui.removable(row, False)
    row["pr"]["state"] = "MERGED"
    assert grove_tui.removable(row, True) == ""
    row["git"]["dirty"] = 2
    assert "2 uncommitted" in grove_tui.removable(row, True)
    assert "did not make" in grove_tui.removable({**row, "elsewhere": True}, True)
    assert grove_tui.removable({**row, "kind": "review", "pr": None, "git": {}}, True) == ""


# --- the repos screen --------------------------------------------------------------------

def test_grove_ui_opens_on_repos_and_edits_rules_for_this_environment(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        await until(pilot, lambda: isinstance(app.screen, grove_tui.ReposScreen) and app.screen.rows, "the repos")
        seen["repos"] = [r["repo"] for r in app.screen.rows]
        await pilot.press("e")
        await pick(app, pilot, "work")
        await pick(app, pilot, "jira:PROJ")
        await pick(app, pilot, "ticket")
        await pick(app, pilot, "true")
        await pick(app, pilot, "true")  # autoReview
        await type_in(app, pilot, "tickets")  # ticketsFolder
        await pick(app, pilot, "local")
        await until(pilot, lambda: len(app.run_blocking.argv) == 1)
        await pilot.press("space")
        seen["off"] = await confirm(app, pilot)  # it has open worktrees: asked first
        await until(pilot, lambda: len(app.run_blocking.argv) == 2, "the toggle")

    ran = drive(grove_mod, [go], start="repos")
    assert seen["repos"] == ["demo", "tool"]
    assert "open worktree(s); they stay as they are" in seen["off"]
    assert ran.argv == [["policy", "demo", "--set", "directPush=true", "--set", "autoReview=true", "--set", "ticketsFolder=tickets"],
                        ["policy", "demo", "--here", "off"]]


def test_repos_screen_shares_a_rule_change_by_pr(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        await until(pilot, lambda: isinstance(app.screen, grove_tui.ReposScreen) and app.screen.rows, "the repos")
        await pilot.press("e")
        await pick(app, pilot, "work")
        await pick(app, pilot, "none")
        await pick(app, pilot, "false")
        await pick(app, pilot, "false")  # autoReview
        await pick(app, pilot, "share")
        await until(pilot, lambda: app.run_blocking.argv)

    ran = drive(grove_mod, [go], start="repos")
    assert ran.argv == [["policy", "demo", "--set", "tracker=none", "--set", "defaultChange=quick", "--share"]]


def test_repos_screen_edits_a_repo_of_your_own_in_place(sb, grove_mod, fakes, monkeypatch):
    """A repo only repos.local.json lists (repos.json empty): FROM repos.local.json,
    and e changes its entry there, with no "this environment or everyone" choice."""
    World(sb, grove_mod, fakes, monkeypatch).repo("demo")
    entries, sb.repos = sb.repos, []
    sb.save_repos()
    (sb.tool / "repos.local.json").write_text(json.dumps({"repos": entries}), encoding="utf-8")
    seen = {}

    async def go(app, pilot):
        await until(pilot, lambda: isinstance(app.screen, grove_tui.ReposScreen) and app.screen.rows, "the repos")
        seen["from"] = [r["from"] for r in app.screen.rows]
        await pilot.press("e")
        await pick(app, pilot, "work")
        await pick(app, pilot, "jira:PROJ")
        await pick(app, pilot, "ticket")
        await pick(app, pilot, "true")
        await pick(app, pilot, "false")  # autoReview
        await type_in(app, pilot, "none")  # ticketsFolder: as it was
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: app.run_blocking.argv)

    ran = drive(grove_mod, [go], start="repos")
    assert seen["from"] == ["repos.local.json"]
    assert "its entry in" in seen["confirm"] and "repos.local.json" in seen["confirm"]
    assert ran.argv == [["policy", "demo", "--set", "directPush=true"]]


# --- model ---------------------------------------------------------------------------

def test_m_switches_the_claudes_model_sets_the_default_or_opens_one_on_a_model(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    fakes.panes[0]["agent_status"] = "idle"

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")  # its claude is idle: /model typed into it
        await pilot.press("m")
        await pick(app, pilot, "opus")
        await until(pilot, lambda: typed(fakes), "/model typed in")
        await pilot.press("m")  # the default, by grove model --default
        await pick(app, pilot, "default")
        await pick(app, pilot, "fable")
        await until(pilot, lambda: app.run_blocking.argv, "grove model run")
        select(app, "quick-Integration")  # no workspace: opened with claude on the model, after a confirmation
        await pilot.press("m")
        await pick(app, pilot, "haiku")
        assert "starts claude --model haiku" in await confirm(app, pilot)
        await until(pilot, lambda: len(app.run_blocking.argv) == 2, "grove open run")

    ran = drive(grove_mod, [go])
    assert typed(fakes) == [("p1", "/model opus")]
    assert ran.argv == [["model", "--default", "fable"], ["open", "demo", "quick-Integration", "--model", "haiku"]]


# --- switch: one worktree, and every limited session ----------------------------------

def test_S_switches_one_worktree_to_another_agent_and_L_every_limited_session(sb, grove_mod, fakes, herdr_env, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")
        await pilot.press("S")
        await pick(app, pilot, "agy")
        seen["confirm"] = await confirm(app, pilot)
        await until(pilot, lambda: app.run_blocking.argv, "grove switch")
        await pilot.press("L")
        await pick(app, pilot, "claude")   # the agent that hit its limit
        await pick(app, pilot, "agy")      # where they go
        seen["bulk"] = await confirm(app, pilot)
        await until(pilot, lambda: len(app.run_blocking.argv) > 1, "grove switch --limited")
        await pilot.press("S")             # backing out switches nothing
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Choose), "the agents")
        await pilot.press("escape")
        await pilot.pause(0.2)

    ran = drive(grove_mod, [go])
    assert "grove switch demo/PROJ-9-Feature --to agy" in seen["confirm"]
    assert "--from claude --to agy --limited" in seen["bulk"]
    assert ran.argv == [["switch", "demo/PROJ-9-Feature", "--to", "agy"],
                        ["switch", "--from", "claude", "--to", "agy", "--limited"]]


def test_S_outside_herdr_says_so_and_runs_nothing(sb, grove_mod, fakes, monkeypatch):
    monkeypatch.delenv("HERDR_ENV", raising=False)
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    async def go(app, pilot):
        select(app, "PROJ-9-Feature")
        await pilot.press("S")
        await pilot.pause(0.3)
        assert not isinstance(app.screen, grove_tui.Choose)

    assert drive(grove_mod, [go]).argv == []
