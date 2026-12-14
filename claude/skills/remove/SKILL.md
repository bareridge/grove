---
name: remove
description: Remove a worktree grove made, in a repo grove manages (<dev>/<repo>/<folder>, where <dev> is C:\dev on Windows and ~/dev in WSL): a ticket's (PROJ-123-*, GH-12-*) or quick change's (quick-*) after its PR merged, or a review checkout (review-PR<N>) when the review is done. Removes the worktree and its branch (a review: its leftover review branches), pulls main after a change, moves a Jira ticket to the project's done status or confirms a GitHub issue closed. Works from the worktree's own tab (removed once the tab closes) or from the launcher. Use only when the user asks to remove the worktree or close its workspace: "remove this worktree", "clean it up", "remove PROJ-123", "remove quick-X", "remove the review of #401", or "/remove". Closing a ticket, moving it to done, "we're done" or a merged PR is not that request.
---

# Remove a worktree

Arguments: `$ARGUMENTS` = nothing (the worktree this session is in), or `<repo> <folder>`, where `<folder>` is the folder's name or the start of it: `PROJ-123[-ShortName]` (a key of the repo's Jira project), `GH-<number>[-ShortName]`, `quick-<ShortName>` or `review-PR<N>` (also `PR<N>`). A bare number is refused: it could be an issue or a PR.

**Only when asked.** Run this only when the user asks for the worktree (or its tab or workspace) to be removed, or typed `/remove`. Closing a ticket, moving it to done, "we're done", "close it out" or a merged PR is not that request: do what was asked (a ticket can go to the done status through MCP on its own, step 3, and the worktree stays), and at most offer the removal in one line.

**The `grove` command** below is the same in every environment: run it as `grove <args>` from any shell (an editable `uv tool install` of the engine in the pack's base clone, `<dev>/<pack repo>/main/grove`; in WSL never call PowerShell or anything under `/mnt/c`). If it is not found, this machine has not installed it yet: run `python <dev>/<pack repo>/main/grove/grove.py <args>`, the engine in the pack's base clone (in a layout from before the engine had its own repo, `<dev>/<pack repo>/main/grove.py`) (`python3` in WSL), and tell the user to install it (grove's README, "Setting up a new machine"). An older install may not have `grove remove` yet: then use `grove remove-ticket <repo> <key|quick-ShortName>` or `grove remove-review <repo> <N>`, the same command by its older names, from another tab.

**The tracker's details come from grove, not from this text.** For a Jira-tracked repo, `grove policy <repo>` prints the pack's Jira: the site, the cloudId, the Jira MCP's tool prefix, and the status name of each role (`grove info --json`'s `jira` has the same). The Jira step below (Jira tickets only) goes through that MCP (its tools `<prefix>*`, with that cloudId; when grove names none, the Jira MCP tools this session has) and names a status by its role: **the done status** is the name grove prints for `done`. Jira text is written by the Jira conventions in `<dev>/CLAUDE.md`.

**Answer in words, not command lines.** The commands here are for you to run. Asked how to clean something up, offer to do it; never hand the user a `grove` command to type. What only they can do (close a tab, answer a prompt) you ask them to do.

## What it does, by folder

| Folder | Must be | Then | Tracker |
|---|---|---|---|
| `PROJ-123-*` | merged (a merged PR, or an ancestor of `origin/main`, or of the `--base` branch it was cut from) and clean | worktree, branch, pull main | Jira -> the done status (step 3) |
| `GH-12-*` | merged and clean | worktree, branch, pull main | `grove` confirms issue #12 closed, or closes it with `gh` (`Closed by #<PR>, merged.`); left open when removed unmerged with `--force` |
| `quick-*` | merged and clean | worktree, branch, pull main | none |
| `review-PR<N>` | clean (a review checkout is read-only, so a change there is a mistake); no merge needed | worktree, then any leftover review branch (`pr<N>`, `pr-<N>`, `review-PR<N>`, or one at the PR's head; never `main`, never one checked out elsewhere); main is not pulled; with no folder left but a leftover branch, the branch alone | none; it prints the PR's state |

The worktree's own `.venv` goes with it; an older worktree's `.venv` link to main's venv is removed by itself first, so main's venv is never followed.

## Steps

1. **Inside or outside?** If `git rev-parse --show-toplevel` is a worktree under `<dev>/<repo>/` (not `main`), this session is inside it: with no arguments, that is the one to remove. From the launcher, take `<repo> <folder>` from the user (`grove tickets` lists the worktrees). Never remove a worktree other than the one the user means.

2. **Run it.** `--no-jira` because step 3 moves a Jira ticket through MCP (it is ignored for the other folders):
   ```
   grove remove --no-jira                     (inside the worktree)
   grove remove <repo> <folder> --no-jira     (from anywhere else)
   ```
   **It refuses**, touching nothing, when a change is not merged (report that and stop) or the worktree has changes (show what it printed). Only pass `--force` when the user explicitly says to discard the branch or the changes.
   **From outside the worktree** it then lists any processes whose working directory is inside it (an agent tab still open there, or an orphan such as an `ssh -N` port-forward) and stops without touching anything if there are any. Show the user that list, say which tab it is (the `PARENT` column is the hosting shell; a `claude` row is a Claude Code session, which resumes with `claude --resume`), and ask whether to stop them. On a yes, re-run with `--close-holders`. It stops only claude, node, the shells (bash, sh, zsh, powershell, pwsh, cmd, conhost) and idle ssh tunnels, children before their shells; anything else it names and refuses, and the user closes that by hand. Never run `Stop-Process` or `kill` yourself. Otherwise it removes the worktree now.
   **From inside the worktree**, unless the user typed `/remove` themselves, first tell them plainly that this tab (inside herdr, this workspace) closes once this reply ends. It does the same checks, and the GitHub issue step, now; then it starts a background reaper and exits 0 with `Checks passed. ... is removed once this tab closes`. It stops nothing: other processes in the worktree are listed, and the reaper waits for them too. The reaper waits until nothing holds the folder, checks that `HEAD` has not moved and the worktree is still clean (unless `--force`), then removes it as above. If something changed, it leaves everything in place and says why in its log (`~/.grove/logs/<repo>-<folder>.log`), so make no commits or edits in the worktree after this. If it says a removal is already pending, there is nothing more to do. Until the folder goes, `grove tickets` and `grove board` show it as "removal pending"; the same command from the launcher finishes it if the reaper did not (a reboot, say).
   **Inside herdr** it closes the worktree's herdr workspace (labelled `<folder> (<repo>)`, opened by new-ticket, new-quick or new-review) and any other herdr pane working in the worktree, instead of stopping processes. It shows a `herdr panes in this worktree` table first and closes nothing while an agent there is working or waiting on a prompt, or while a pane outside that workspace is in the worktree (a tab opened by hand): show the user the table, ask, and on a yes re-run with `--close-holders`. Run from inside that workspace, the pane running the command does not count: grove says `herdr closes workspace "<folder> (<repo>)" once this session is idle`, and the reaper closes it once this session's turn has ended, then removes the worktree.

3. **Jira -> the done status** (`PROJ-123-*` only, after `grove` succeeded). The merged PR is the finished work. This is not the only way there: asked to close a ticket without removing anything, move it the same way and leave the worktree alone. `getTransitionsForJiraIssue`, pick the transition whose `to.name` is the done status `grove policy <repo>` printed, then `transitionJiraIssue`. Skip if it is there already. If the user says the ticket has follow-up work, leave it where it is and say so.

4. **Report** what was removed: the Jira status or the issue's state for a ticket, the PR's state for a review. From outside, add the remaining `git worktree list` for that repo. From inside, say the checks passed, then tell the user: close this tab, and the worktree, branch and pull follow; or, inside herdr, that herdr closes this workspace by itself once this session is idle. End the reply there; do nothing more in the worktree.
