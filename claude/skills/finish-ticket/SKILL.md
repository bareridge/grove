---
name: finish-ticket
description: Finish the ticket or quick change this session is working on in its git worktree. Rebases the branch on main (or on the integration branch it was cut from with --base), pushes it, and opens a PR against that branch titled "PROJ-123: <summary>" or "GH-12: <summary>" (a quick change's title has no key); for a Jira ticket, moves it to the project's review status (grove policy names it); for a GitHub issue, the PR body says "Closes #12" so merging closes it. In a repo whose policy has directPush (and is not protected), a quick change can instead be pushed straight to main when the user asks to skip the PR, and a no-code ticket (its notes in the repo's tickets folder) is pushed straight to main unless the user asks for a PR. Use when the user says "finish the ticket", "open the PR", "ship it", or "put PROJ-123 up for review".
---

# Finish a ticket or a quick change

Run this from inside the worktree (`<dev>/<repo>/PROJ-123-ShortName`, `<dev>/<repo>/GH-12-ShortName` or `<dev>/<repo>/quick-ShortName`, where `<dev>` is `C:\dev` on Windows and `~/dev` in WSL; `PROJ-123` stands for a key of the repo's Jira project). The user asking for this is the explicit request to push and open a PR; nothing else in the repo guardrails is relaxed.

**The tracker's details come from grove, not from this text.** `grove policy <repo>` shows the repo's policy (its tracker, `directPush`, `protected`, `ticketsFolder`) and, for a Jira-tracked repo, the pack's Jira: the site, the cloudId, the Jira MCP's tool prefix, and the status name of each role (`grove info --json`'s `jira` has the same). The Jira steps below (Jira tickets only) go through that MCP (its tools `<prefix>*`, with that cloudId; when grove names none, the Jira MCP tools this session has) and name a status by its role: **the review status** (its PR is open) and **the done status** are the names grove prints for `review` and `done`. A ticket's link is `https://<site>/browse/<KEY>`. Jira text is written by the Jira conventions in `<dev>/CLAUDE.md`.

**The `grove` command** below is the same in every environment, from any shell. If it is not found, run `python <dev>/<pack repo>/main/grove/grove.py <args>`, the engine in the pack's base clone (in a layout from before the engine had its own repo, `<dev>/<pack repo>/main/grove.py`) (`python3` in WSL), and tell the user it is not installed (grove's README, "Setting up a new machine").

**A repo worked through a fork** has its PRs on the fork, not on the upstream it was cloned from: `grove policy <repo>` then says so ("PRs on `<owner>/<name>`, pushed through remote `<remote>`"). Below, `<remote>` is that remote, and every `gh pr` command takes `-R <owner>/<name>`; a repo it does not name has `<remote>` = `origin` and needs no `-R`.

**Answer in words, not command lines.** The commands here are for you to run. When the user asks what comes next (after the PR, after the merge), do it or offer to; never hand them a command to type.

## Steps

1. **Check where you are.** `git rev-parse --show-toplevel` must be `<dev>/<repo>/<branch>` and not `.../main`. The branch name says which kind this is: `quick-...` is a quick change with no ticket; otherwise its prefix is the ticket key, and the repo's tracker (`grove policy <repo>`) says where the ticket lives: `jira:<PROJECT>` for `<PROJECT>-123`, `github:<owner>/<name>` for `GH-12` (issue #12 of that repo). If the tree has uncommitted changes, stop and tell the user what is uncommitted. Do not commit on their behalf unless they ask.
   **The base branch.** A change cut with `--base` (`/start-ticket ... --base <branch>`) belongs on an integration branch, not main: grove recorded it, and every step below that says `<base>` means that branch, else `main`:
   ```
   git config --get branch.<branch>.grove-base
   ```
   If that is empty, it means `main`. Say which base you are finishing against when it is not main.
   **An epic's integration branch** (`git config --get branch.<branch>.grove-epic` names an epic) is not finished here: its PR stays a draft and its ticket in the start status until the user calls the epic ready. Follow `/epic` instead (its "branch ticket's own pushes" to push and open the draft, its "finish" when the epic is ready), and say so.

2. **Rebase on the base.**
   ```
   git fetch <remote>
   git rebase <remote>/<base>
   ```
   If the rebase hits conflicts, `git rebase --abort`, report the conflicting files, and stop. If `<remote>/<base>` does not exist (the integration branch was never pushed, or is gone), say so and stop: the PR has nothing to go against.

   **The repo's preFinish check.** When `grove policy <repo>` shows a `PREFINISH` command, run `grove pre-finish` in the worktree before anything is pushed (`grove publish` and `publish-quick` run it themselves). If it fails, stop: its output is shown and nothing is pushed; fix what it reports, commit, and run it again. Only when the user says to go past it, run `grove pre-finish --skip-pre-finish` (it prints the line to put in the PR body, `PR body line: ...`; add that line to the PR body in step 5), or pass `--skip-pre-finish` to `grove publish`. A repo with no `preFinish` has nothing to run.

3. **Run the repo's tests** if the CLAUDE.md/AGENTS.md names a suite and you have not run it since the last change. Report failures and stop on red.

   **Quick change, no PR.** A quick change opens a PR by default. **Only in a repo whose policy has `directPush` true and `protected` false** (`grove policy <repo>`), when the user asks to skip the PR ("push it straight to main", "no PR"), push it directly instead of steps 4-6:
   ```
   grove publish-quick <repo> <ShortName>
   ```
   It checks the commit identity like step 4 (`--anyway` only when the user says so), rebases on `origin/<base>`, pushes to `<base>` (main, or the recorded base), and pulls `main`. Then report what was pushed, offer to remove the worktree (here: it goes once this tab closes; or from the launcher), and stop. In any other repo review is never skipped (a `protected` repo, whatever its `directPush` says; grove refuses there too): say so and open the PR. A code ticket always goes through a PR.

   **No-code ticket.** A ticket whose worktree has `<ticketsFolder>/<branch>/` (`grove policy <repo>` shows the repo's `ticketsFolder`) is a no-code ticket: its change is its notes. Before finishing, check the notes are current: the README's Status and Log say where the work stands, its Confluence line has the page's URL when there is one, and the ticket has a comment with the result. In a repo that may skip the PR (`directPush`, not `protected`) it skips the PR **by default** (a PR only when the user asks for one); elsewhere it takes steps 4-6 like any ticket. To skip it:
   ```
   grove publish <repo> <branch>
   ```
   It refuses a code ticket. Then move the ticket by where the work stands, instead of step 6 (Jira through the MCP as there; a GitHub issue is closed with `gh issue close` only when the work is done, otherwise left open):
   - **the work is done**: leave it in the start status and say so; `/remove` moves it to the done status when the worktree goes, or move it there now if the user asks to close it.
   - **waiting on someone** (a vendor, an approval, a user to test): **the review status**.
   Add a comment with the result and the link to the notes on main, `https://github.com/<owner>/<repo>/tree/main/<ticketsFolder>/<branch>`. Report what was pushed and the ticket's status, and offer to remove the worktree.

4. **Check the commit identity, then push.** Run `grove check-identity` in the worktree first: when `config.json` has `identities` for this repo, it refuses a branch with a commit whose author or committer email is not the repo's, and names the commits. Stop on a refusal and tell the user which commits (and that `grove setup install` sets the identity in the clone); push past it with `--anyway` only when the user says so. It also enforces the repo's policy `commitRules` (a required human `Signed-off-by:`, no AI trailers such as `Co-Authored-By: Claude`, `Claude-Session:` or "Generated with"): on a refusal it names each commit and the fix (`git commit --amend -s`, a rebase that rewords the trailer away); make that fix, then rerun. With neither configured it checks nothing. Then `git push -u <remote> <branch>`; after a rebase of an already-pushed branch use `--force-with-lease`. Never push to `main` or to the base branch.

5. **Open the PR, against the base.** Body: what changed and why, how it was tested, ending with the line `🤖 Generated with [Claude Code](https://claude.com/claude-code)`. When the base is not main, the body's first paragraph says so (`Part of <base>: merges into that integration branch, not main.`), so a reviewer does not expect it on main.
   - Jira ticket: title `<KEY>: <summary>`, where the summary is the Jira summary (`getJiraIssue`) tightened to one line, or what the user said the ticket does. The body links the ticket, `https://<site>/browse/<KEY>` with the site grove printed (without a site, the key alone).
   - GitHub issue: title `GH-12: <summary>`, where the summary is the issue title (`gh issue view 12 -R <owner>/<name> --json title`) tightened to one line. The body's first line is `Closes #12`, so merging the PR closes the issue (write `Closes <owner>/<name>#12` if the tracker repo is not this repo's own `origin`). No Jira link, no Jira step.
   - Quick: title `<summary>` with no key, from what the user said the change does or from its commits. No Jira link.
   ```
   gh pr create [-R <owner>/<name>] --base <base> --head <branch> --title "<title>" --body-file <tmpfile>
   ```
   If a PR for the branch already exists, `gh pr view` and skip creation (check its base is `<base>`; `gh pr edit --base <base>` if not). In WSL `gh` is the Linux one, logged in there; if it is missing or logged out, say so (`gh auth login`) and stop rather than reaching for Windows' `gh.exe`.

6. **Jira -> the review status** (Jira tickets only; skip for a GitHub issue, whose PR's `Closes #12` is all it needs, and for a quick change). `getTransitionsForJiraIssue`, pick the transition whose `to.name` is the review status `grove policy` printed, then `transitionJiraIssue`. Skip if the ticket is already there. Then add a comment with the PR link via `addOrEditJiraIssueComment`.

7. **Report.** PR URL (and its base, when not main), Jira status (Jira tickets) or that merging closes issue #12 (GitHub issues), and, in one line, that once it merges you can remove the worktree when asked, here (it goes once this tab closes) or from the launcher; for a Jira ticket that also moves it to the done status, for a GitHub issue it confirms the issue closed.
