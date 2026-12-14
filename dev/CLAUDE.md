# CLAUDE.md — <dev>

Claude Code reads this file in every session under `<dev>`, the folder holding grove's pack repo and every repo this environment works with: `C:\dev` on Windows, `~/dev` in WSL.

This file is installed by `grove setup install` from `dev/CLAUDE.md` in the pack's repo, the same file in every environment. Edit it in a worktree of that repo and run `uv run grove setup install` there, or edit it here and run `uv run grove setup capture` from such a worktree to copy it back; then commit through the normal workflow.

## The layout
```
<dev>/
  <repo>/
    main/                     base clone: main only, only ever pulled, never edited
    PROJ-123-ShortName/       a Jira ticket's worktree, branch name = folder name
    GH-12-ShortName/          a GitHub issue's worktree (a repo tracked in GitHub Issues)
    quick-ShortName/          a quick change's worktree: no ticket, still a PR
    review-PR401/             someone else's PR #401, checked out to review: detached, read-only
```

`repos.local.json` (local, in the pack repo's base clone) lists this environment's repos (the developer's own too) with URL and policy (scope, tracker, default change, direct push, protected); `config.json` beside it names those worked with here (without a list, all). Committed: `repos.example.json` seeds it; `repos.json`, empty, holds entries shared by PR. Each repo's own CLAUDE.md (or AGENTS.md) has its conventions.

## The launcher tab
A session started in `<dev>` itself (a terminal there running `claude`) or in a repo's `main` folder is the launcher. The user asks in words; you act, through the skills and `grove`. **Never answer with a command line: do it, or offer to.** `grove`'s full reference, for you, is the Command reference in grove's README. The user can ask you to:
- **Sort out tickets** in each repo's tracker: check them against the code, comment, close or decline them; **create** one per the conventions below and start it.
- **Start a ticket, a quick change or a review** (`start-ticket`, `start-review`): the worktree is made from the freshly pulled base clone, with its dependencies; a Jira ticket moves to the start status. Follow the repo's policy; ask "ticket or quick?" only when that leaves it open and the change does not make it obvious. An epic's steps may start from its epic tab too. Hand back the path and stop: the work happens in a dedicated agent tab there (inside herdr, grove opens a workspace `<folder> (<repo>)` running its agent: claude by default, or the one `--agent` names, such as `opencode`, from those the pack offers).
- **Finish** (`finish-ticket`, inside the worktree): rebase, push, a PR titled `PROJ-123: <summary>`, `GH-12: <summary>` (body `Closes #12`) or plain `<summary>` for a quick change; a Jira ticket moves to the review status.
- **Remove** (`remove`, only when asked): a merged, clean change goes with its branch, main is pulled, a Jira ticket moves to the done status (a GitHub issue is confirmed or made closed); a review checkout needs no merge and moves no tracker. From its own tab it goes once that tab closes; from the launcher, now, unless a tab is open in it and the user keeps it.
- **See what is open** (each worktree, its agent state, its ticket's or PR's status), or **work with another repo** (cloned and listed here, or added to `repos.json` by PR for everyone).

Jira statuses go by role: **start**, **review** (PR open), **done**, **declined**; grove gives the skills their names.

The launcher does not do a ticket's work; the ticket's own tab does. Asks of no repo (the user's Jira queue, research, notes) belong in the **desk**, a session in `<desk>` (`C:\desk`, `~/desk`) with its own CLAUDE.md: point the user there. Two exceptions: improvements to the launcher itself (the pack's repo: this file, the skills, `grove.py`), still in a worktree of their own; and a small edit the user explicitly asks for.

## Rules
- One change = one branch = one worktree = one agent session. Every change gets a worktree, including tiny fixes.
- **The repo's policy decides ticket or quick first.** A repo with no tracker never gets a ticket, every change is quick. A repo whose default is quick gets a quick change unless the user asks for a ticket. A ticket's key comes from the repo's own tracker.
- **Otherwise a change gets a ticket when someone else needs to see it**: anything users will notice, work spanning days. A micro change (a typo, a one-line fix, a config tweak, a small refactor) is a **quick change**, so nobody is asked for a ticket per tweak: its own worktree and a PR with no key, no tracker step; no long-running branch collects small changes. One that grows into something others should see gets a ticket, its key mentioned in the PR.
- Never edit files in a `main` folder. If this session is in one, start a ticket or a quick change and hand the user the worktree path.
- **Review checkouts are read-only**: never edited or committed to, nothing posted to the PR unless the user asks; changes go back to the author, and a fix of your own is its own change. Never hand-make a review folder or `pr<N>` branch.
- **A worktree is removed after its PR merges, and only when the user asks**, as is closing its tab or workspace; keep `git worktree list` short by offering it. Closing a ticket, moving it to the done status, "we're done" or a merged PR is not that request: a ticket can go there with the worktree left alone; at most offer the removal in one line.
- **Integration branches and epics.** A big task is a Jira epic (or, in a GitHub-tracked repo, an issue whose task list or sub-issues are its steps; a step is closed once its PR merges there): its children are the plan (a step is a Backlog child once identified); one child's branch, the branch ticket's, is the integration branch, which alone merges to main. Steps are cut from it, done once merged there; later work on the result is a follow-up, a quick change cut from the branch, not commits on a merged step. The branch ticket stays in the start status, its PR a draft, until the user calls the epic ready: every step done, the result to their liking. The branch's tab is the **epic tab** (`epic` skill). Only when the user names the branch or the ticket plainly belongs to one; else main.
- **Skipping review.** A `protected` repo never does: every change there is a PR, whatever its `directPush` says; GitHub's branch protection is the real guard. A repo with `directPush` may push a quick change straight to main when the user asks and it is genuinely trivial; the PR stays the default. Add it only where nobody else reviews.
- **No-code tickets.** A ticket whose work is configuration, investigation or admin, not code (DNS records, an Entra app, a vendor's settings), in a repo whose policy names a tickets folder (`ticketsFolder`, e.g. `tickets/`), is started as no-code: an ordinary ticket worktree whose work lives in `<ticketsFolder>/<folder>/` (a README: what, status, a dated log). The goal is the work done, recorded in the ticket as comments, and its topic's Confluence page kept current. In a directPush repo its notes reach main without a PR unless the user asks for one. Jira statuses as for any ticket.
- **Data lives once.** Gitignored data, caches, run outputs, `.env` originals and `*.local.json` credentials exist once, under the repo's `main` clone; a worktree checks out code only, never its own copy. Before running anything in a worktree that reads `data/` or `out/`, confirm the project resolves them to `main` (the repo's own CLAUDE.md says how); one that still computes paths relative to its own file adopts that module first, committed on the ticket.
- **Secrets, where the grove bridge's secret broker is set up** (grove's `secret` command; elsewhere nothing here changes): never ask the user to paste a secret in chat, and never print, echo or commit one. An agent that needs a secret asks through that command (`run --env NAME -- <command>` gives it to one command's environment, `get NAME --to-file` to a 0600 file); the user types it on their phone, it is encrypted to that command alone, and the value stays out of the transcript.
- **Telling the user, where the grove bridge's notify socket is set up** (grove's `notify` command; elsewhere nothing here changes): an agent tells the user's phone when a long task has finished, it needs their input, or a result is waiting, with a short title and body. It never blocks the agent, no progress chatter, and never a secret in one.
- **Running a checkout.** "Fire up the app" is grove's `serve` task, in that checkout's tab. Grove, not hand work, finishes a failed setup (an empty `.venv`).

## Two environments
A Windows PC with WSL has two independent environments, **Windows** (`C:\dev`) and **WSL** (`~/dev` in Ubuntu), each with its own clones, worktrees, `config.json`, skills, memory, GitHub login and `grove`. Each repo lives in one, the one whose `config.json` lists it. WSL uses nothing from Windows: no PowerShell, no repo under `/mnt/c`. In the Windows herdr, a pane on the saved machine `WSL` is a WSL shell: start and remove WSL tickets there.

<!-- grove: include dev/conventions.md -->

## GitHub Issues conventions
For repos whose tracker is `github:<owner>/<name>` (the repo's policy): usually a developer's own repo, an entry in their `repos.local.json`.
- A ticket is an issue in that repo; its key is `GH-<number>` and its branch and worktree `GH-<number>-ShortName`. The key is local to the repo, so `GH-12` always means `#12` of the repo the worktree is in.
- Create one with `gh issue create -R <owner>/<name> --title "..." --body "..."` (assigned to the user, `--assignee @me`, unless they name someone else), then start it as a ticket.
- There are only two states, open and closed. Nothing moves when work starts or a PR opens. The PR body carries `Closes #<number>` so merging closes the issue; `/remove` closes it with `gh` if that did not happen.
- None of the Jira conventions (issue types, labels, epics, smart-link cards) apply. Mention another issue as `#<number>`, which GitHub links itself.
