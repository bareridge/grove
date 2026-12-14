---
name: start-review
description: Check out someone else's pull request to review it, in a repo grove manages. Fetches the PR's head and creates a read-only, detached review checkout at <dev>/<repo>/review-PR<N> (C:\dev on Windows, ~/dev in WSL) with no local branch, installs dependencies like a ticket's worktree, and reports the path for a dedicated agent tab, where /review-pr does the review. Run again for the same PR, it moves the checkout to the PR's new head. Use when the user says "review PR 401 in <repo>", "check out #401 so I can review it", "start a review of <PR link>", or "the author pushed again, update the review".
---

# Start a PR review

Arguments: `$ARGUMENTS` = `<repo> <PR#>`. A PR link (`https://github.com/<owner>/<repo>/pull/401`) gives both: the repo is the folder under `<dev>` whose `origin` is that GitHub repo (usually the same name), the number is 401. `401`, `#401` and `PR401` all work.

A **review checkout** is `<dev>/<repo>/review-PR<N>`, a git worktree detached at the PR's head commit with no local branch, and **read-only** (the rule in `<dev>/CLAUDE.md`). No tracker moves for a review.

**The `grove` command** below is the same in every environment: run it as `grove <args>` from any shell (an editable `uv tool install` of the engine in the pack's base clone, `<dev>/<pack repo>/main/grove`; in WSL never call PowerShell or anything under `/mnt/c`). If it is not found, this machine has not installed it yet: run `python <dev>/<pack repo>/main/grove/grove.py <args>`, the engine in the pack's base clone (in a layout from before the engine had its own repo, `<dev>/<pack repo>/main/grove.py`) (`python3` in WSL), and tell the user to install it (grove's README, "Setting up a new machine").

**Answer in words, not command lines.** The commands here are for you to run. Asked how to review a PR, or to update a review after the author pushed, do it or offer to; never hand the user a `grove` command to type.

## Steps

1. **Parse the arguments.** If the repo or the PR number is missing, ask. Repos are the folders under `<dev>` that have a `main/.git`.

2. **Create the checkout.**
   ```
   grove new-review <repo> <PR#>
   ```
   Add `--agent <kind>` when the user names the agent to review in (`opencode`, `claude`, `agy`).
   It reads the PR with `gh` (warning if it is merged or closed), pulls the base clone, fetches `refs/pull/<N>/head`, runs `git worktree add --detach <dev>/<repo>/review-PR<N> <head>`, and installs dependencies as for a ticket (its own `.venv` built by uv, with `uv sync --frozen` where there is a `uv.lock`, a `.env` copy and the worktree setup's other files, `npm ci`; both leave the lockfiles as the PR has them; the setup's `run` commands are skipped, since they would run the PR's code, unless the repo's setup opts in). Data and caches stay in main.
   If the folder exists already, it is the same review: the command moves it to the PR's current head and lists the commits pushed since (or says the PR was rebased), so a second look starts from there.
   If it fails (no base clone, base not on clean main, gh cannot read the PR), report the message and stop. Do not work around it by hand.

3. **Report and stop.** Give the path on its own line, the PR's title and state, and tell the user to open a dedicated agent tab in that folder (inside herdr, the workspace grove opened), run `claude` there if it is not running, and run `/review-pr` in it. Do not `cd` into it, read its code, or start the review from this session.
   **Inside herdr** (the output has a `herdr workspace "..."` step) the tab already exists: a workspace labelled `review-PR<N> (<repo>)` with claude started in it. Say that, with the workspace id it printed; if claude is waiting at a prompt, that is usually the folder trust check, answered in that workspace.
   When the review is done, removal is the `remove` skill, run only when the user asks: in the review's own tab (the checkout goes once the tab closes), or from the launcher with `<repo> review-PR<N>`.
