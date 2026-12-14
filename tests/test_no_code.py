"""No-code tickets: a repo whose policy names a ticketsFolder can start a ticket
whose work is not code (grove new-ticket --no-code). It is an ordinary ticket
worktree, with its notes scaffolded in <ticketsFolder>/<folder>/README.md and
a brief for its claude; in a directPush repo grove publish pushes it straight to
main, which a code ticket never is."""
from __future__ import annotations

import json

from test_repos_local import make_local, read, write


def notes_repo(sb, **policy):
    return sb.add_repo("ws", ticketsFolder="tickets", directPush=True, **policy)


def test_no_code_ticket_scaffolds_its_notes_and_brief(sb):
    notes_repo(sb)
    r = sb.grove("new-ticket", "ws", "PROJ-9841", "LimitToCRMUsers", "--no-code", "--note", "Start with the Entra app.")
    wt = sb.dev / "ws" / "PROJ-9841-LimitToCRMUsers"
    readme = wt / "tickets" / "PROJ-9841-LimitToCRMUsers" / "README.md"
    text = readme.read_text(encoding="utf-8")
    assert text.startswith("# PROJ-9841: LimitToCRMUsers\n")
    assert "[PROJ-9841](https://jira.example.invalid/browse/PROJ-9841)" in text
    assert "## Log" in text and "Confluence: (no page yet)" in text
    # Left for its claude to fill in and commit.
    assert sb.git("status", "--porcelain", cwd=wt) == "?? tickets/"

    brief = sb.home / ".grove" / "briefs" / "ws-PROJ-9841-LimitToCRMUsers.md"
    b = brief.read_text(encoding="utf-8")
    assert "a no-code ticket" in b and "tickets/PROJ-9841-LimitToCRMUsers/README.md" in b
    # The pack's Jira (this checkout's pack.json): its MCP and cloudId, its start status.
    mcp = "the Jira MCP (its tools mcp__jira__*, cloudId 00000000-0000-4000-8000-000000000000)"
    assert f"comments on the ticket (addOrEditJiraIssueComment, through {mcp})" in b
    assert "Jira conventions in CLAUDE.md" in b and "Confluence conventions in CLAUDE.md" in b
    # No Jira token in the sandbox: the claude moves the ticket instead.
    assert f"First: move PROJ-9841 to In Progress through {mcp}" in b
    assert "grove publish, no PR" in b  # a directPush repo
    assert b.rstrip().endswith("Start with the Entra app.")
    # No herdr: grove says what to tell the claude.
    assert f'Read your brief at {brief} and follow it.' in r.out


def test_no_code_brief_without_direct_push_finishes_by_pr(sb):
    sb.add_repo("ws", ticketsFolder="notes/tickets")
    sb.grove("new-ticket", "ws", "PROJ-3", "Audit", "--no-code", "--no-jira")
    assert (sb.dev / "ws" / "PROJ-3-Audit" / "notes" / "tickets" / "PROJ-3-Audit" / "README.md").is_file()
    b = (sb.home / ".grove" / "briefs" / "ws-PROJ-3-Audit.md").read_text(encoding="utf-8")
    assert "a PR with the notes" in b and "Also, from me" not in b


def test_no_code_refusals(sb, repo):
    assert "no folder for no-code tickets" in sb.grove("new-ticket", "demo", "PROJ-1", "X", "--no-code", ok=False).err
    assert "--set ticketsFolder=tickets" in sb.grove("new-ticket", "demo", "PROJ-1", "X", "--no-code", ok=False).err
    assert "give it with one of them" in sb.grove("new-ticket", "demo", "PROJ-1", "X", "--note", "hi", ok=False).err
    assert not (sb.dev / "demo" / "PROJ-1-X").exists()


def test_publish_pushes_a_no_code_ticket_but_never_a_code_ticket(sb):
    base = notes_repo(sb)
    sb.grove("new-ticket", "ws", "PROJ-5", "Code", "--no-jira")
    code = sb.dev / "ws" / "PROJ-5-Code"
    sb.commit(code, {"app.py": "x = 1\n"})
    assert "is a code ticket" in sb.grove("publish", "ws", "PROJ-5", ok=False).err

    sb.grove("new-ticket", "ws", "PROJ-6", "Dns", "--no-code", "--no-jira")
    wt = sb.dev / "ws" / "PROJ-6-Dns"
    assert "uncommitted changes" in sb.grove("publish", "ws", "PROJ-6-Dns", ok=False).err
    sha = sb.commit(wt, {"tickets/PROJ-6-Dns/check.txt": "SPF ok\n"}, "PROJ-6: notes")
    r = sb.grove("publish", "ws", "PROJ-6")
    assert "ticket was not moved" in r.out
    assert sb.git("rev-parse", "main", cwd=sb.origin / "ws.git") == sha
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha
    # Pushed to main, so it is merged: removed like any ticket.
    sb.grove("remove", "ws", "PROJ-6-Dns", "--no-jira")
    assert not wt.exists()


def test_publish_refuses_a_repo_without_direct_push(sb):
    sb.add_repo("ws", ticketsFolder="tickets")
    sb.grove("new-ticket", "ws", "PROJ-7", "Dns", "--no-code", "--no-jira")
    assert "never skips review" in sb.grove("publish", "ws", "PROJ-7", ok=False).err


def test_publish_quick_is_publish_of_a_quick_folder(sb):
    base = notes_repo(sb)
    sb.grove("new-quick", "ws", "Tiny")
    sha = sb.commit(sb.dev / "ws" / "quick-Tiny", {"t.txt": "x\n"})
    sb.grove("publish", "ws", "quick-Tiny")
    assert sb.git("rev-parse", "HEAD", cwd=base) == sha


def test_tickets_folder_is_set_shown_and_dropped_by_policy(sb):
    sb.add_repo("mine", clone=False)
    make_local(sb)
    sb.grove("policy", "mine", "--set", "ticketsFolder=tickets")
    assert read(sb.tool / "repos.local.json")["repos"][0]["ticketsFolder"] == "tickets"
    assert "TICKETSFOLDER" in sb.grove("policy").out
    assert "not a folder inside the repo" in sb.grove("policy", "mine", "--set", "ticketsFolder=../x", ok=False).err
    sb.grove("policy", "mine", "--set", "ticketsFolder=none")
    assert read(sb.tool / "repos.local.json")["repos"][0]["ticketsFolder"] is None


def test_a_missing_tickets_folder_is_no_gap_to_warn_about(sb):
    """repos.example.json gives workspace a ticketsFolder; an entry
    written before the key existed is not warned about (it is opt-in)."""
    entry = {"name": "ws", "url": "https://github.com/acme/ws.git", "scope": "work",
             "tracker": {"type": "jira", "project": "PROJ"}, "defaultChange": "ticket", "directPush": True}
    write(sb.tool / "repos.example.json", {"repos": [{**entry, "autoReview": False, "ticketsFolder": "tickets"}]})
    write(sb.tool / "repos.local.json", {"repos": [entry]})
    r = sb.grove("policy")
    assert "used to give it" not in r.text
    assert json.loads((sb.tool / "repos.local.json").read_text(encoding="utf-8")) == {"repos": [entry]}
