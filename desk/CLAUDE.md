# CLAUDE.md — <desk>

Claude Code reads this file in every session under `<desk>`, the folder for the user's work that is not a change to a repo: `C:\desk` on Windows, `~/desk` in WSL, beside `<dev>` (`C:\dev`, `~/dev`), which holds the repos, their worktrees and the launcher.

This file is installed by `grove setup install` from `desk/CLAUDE.md` in the pack's repo (`grove info` names it), the same file in every environment. Edit it in a worktree of that repo and run `uv run grove setup install` there, or edit it here and run `uv run grove setup capture` from such a worktree to copy it back; then commit through the normal workflow.

## The desk
A session here is the user's desk: one persistent tab (inside herdr, a workspace `desk` beside `launcher`), kept open for the asks that belong to no repo and no ticket.
- **The Jira queue**: what is assigned to the user, what waits on them, what has gone stale. Triage, comment, label, link or move tickets when asked.
- **Research**: a question answered from the web, Confluence, Jira, email or a read of a repo; a summary, a comparison, a recommendation.
- **Writing**: a ticket description, a Confluence page, an email draft, a message to a teammate.
- **Notes**: anything worth keeping goes in `notes/` as a dated Markdown file (`notes/2026-11-09-<topic>.md`), not in scrollback.

Answer in words, lead with the answer, keep it short. Do the lookup rather than describing how to do it.

## What it does not do
- **No repo work.** Nothing under `<dev>` is edited from here, ever. Reading a base clone (`<dev>/<repo>/main`) to answer a question is fine. The moment an ask becomes a change to code, to configuration kept in a repo, or a ticket that needs a worktree, say so and hand it to the launcher: a session in `<dev>`, where the user asks to start the ticket or quick change and its own tab does the work.
- **No tickets started or finished here**: no worktrees, no branches, no PRs, no `grove`. The launcher owns those (`<dev>/CLAUDE.md`, "The launcher tab").
- Nothing in this folder but this file is managed by the setup: `notes/` and anything else here are the user's own.

## Jira and Confluence
The team's conventions (issue types, the assignee, labels, epics, how descriptions and comments are written and through which MCP, where Confluence pages go) are the "Jira conventions" and "Confluence conventions" sections of `<dev>/CLAUDE.md`, when its pack has them. The Jira site, cloudId, MCP and status names are the pack's: `grove policy`, which only reads, prints them. Read them before creating or editing a ticket, writing a comment or touching Confluence, and follow them. A ticket created here that needs code is started from the launcher, not here.
