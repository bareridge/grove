---
name: epic
description: Run a big task, a Jira epic (or a GitHub epic issue, GH-33) whose steps merge into one integration branch, from its epic tab (the integration branch's own worktree tab, <dev>/<repo>/PROJ-123-ShortName). Shows the plan (the epic's children with status, worktree, agent and PR, and the integration PR), adds a step (grove epic --add: a child Task by the Jira conventions, Backlog), starts a step (its worktree cut from the integration branch), merges a step's PR into the branch (grove epic --merge: pull, the done status, the integration PR's Plan), marks one done on the branch itself (--done), mirrors the plan in the integration PR's body (--sync-pr), records which branch is the epic's integration branch, and finishes the epic (rebase the branch on main, mark its draft PR ready, the branch ticket to the project's review status). Use when the user says "/epic", "where are we on the epic?", "add a step for X", "start the next step", "start PROJ-123" in an epic tab, "merge PROJ-123 into the branch", "PROJ-123 is done", "this is PROJ-123's integration branch", or "the epic is ready".
---

# Run an epic

Arguments: `$ARGUMENTS` = nothing or `show` (the plan), `add <what the step is>`, `start <KEY> [ShortName]`, `merge <KEY>`, `done <KEY>`, `sync`, `link <EPIC>`, or `finish`, where `<KEY>` is a step's key (`PROJ-123`, the repo's Jira project). Without arguments, show the plan and say what comes next.

A **small task** is one ticket, one tab, `/finish-ticket`, `/remove`. A **big task** is a Jira **epic**, and these are its rules (`<dev>/CLAUDE.md`, "Integration branches and epics"):
- **The epic is the checklist.** Every step is a child Task of the epic. A step identified but not started is created as a Backlog child at once, so the child list is the plan: a new child's first status (Backlog) = identified, the start status = being worked, the review status = its PR is open, the done status = merged into the integration branch.
- **One integration branch alone merges to main**: the branch of one child, the **branch ticket** (e.g. PROJ-11 for epic PROJ-10). grove records it (`branch.<name>.grove-epic`). The branch ticket stays in the start status until the integration PR is marked ready and merges; then it goes to the done status, and the epic with it. So the epic's open children are always the unfinished steps plus the branch ticket.
- **Each step is its own worktree cut from the integration branch**, its PR going there. A step is done when that PR merges into the branch (`grove epic --merge` moves it to the done status, as `/remove` would), not when the branch reaches main.
- **The integration PR stays a draft** until the user calls the epic ready. Never mark it ready or merge it early, not even because the work happens to be default-off.

**The epic tab** is the integration branch's own tab, where this skill runs: a third kind beside the launcher and a ticket's tab. It does the branch ticket's work, previews the combined result (`grove serve`, as for any checkout), starts the epic's steps with the right base, and keeps the epic's Jira in order. Starting a step from here is allowed; the step's work still happens in the step's own tab, never here.

**The `grove` command** below is the same in every environment, from any shell. If it is not found, run `python <dev>/<pack repo>/main/grove/grove.py <args>`, the engine in the pack's base clone (in a layout from before the engine had its own repo, `<dev>/<pack repo>/main/grove.py`) (`python3` in WSL) and tell the user it is not installed (grove's README, "Setting up a new machine").

**The tracker's details come from grove, not from this text.** `grove policy <repo>` prints the pack's Jira: the site, the cloudId, the Jira MCP's tool prefix, and the status name of each role (`grove info --json`'s `jira` has the same). The Jira steps here go through that MCP (its tools `<prefix>*`, with that cloudId; when grove names none, the Jira MCP tools this session has) and name a status by its role: **the start status** (being worked), **the review status** (its PR is open), **the done status** and **the declined status** are the names grove prints for `start`, `review`, `done` and `declined`. Jira text is written by the Jira conventions in `<dev>/CLAUDE.md`.

**GitHub-tracked repos** (`grove policy <repo>` says `github:<owner>/<name>`): the epic is a GitHub issue, `GH-33`; its steps are the issues in its task list and its sub-issues; the branch ticket is the step whose branch is the integration branch. The `grove epic` verbs above are the same (`GH-12`, `#12` and `12` all name a step), with `gh` instead of a Jira token and no MCP: a step is **Open**, or closed and shown with the done status (closed as completed) or the declined status (closed as not planned); WAITS ON is always empty; `--add` creates the issue and lists it in the epic's task list; `--merge` and `--done` close the step's issue (a PR into the integration branch does not close it by itself); `--start` briefs the step's claude to read its issue and the epic's with `gh issue view`. The plan, the PR's Plan and `--json` have the same shape.

**Steps in other repos** (a GitHub epic whose task list names `<owner>/<name>#12` of another repo grove knows): each such step is worked in its own repo, cut from that repo's integration branch (the one it records for the epic, `grove epic <owner>/<name>#33 --link <branch> --repo <repo>`, else a branch there of the same name as the epic's own). `grove epic` shows a REPO column and each repo's branch and PR; name such a step by its full ref (or `<repo>#12`) in `--start`, `--merge` and `--done`; `--sync-pr` writes the Plan into every repo's integration PR, each linking the others. When `grove epic` warns that a repo has steps but no integration branch, offer to create it (pushing main to a branch of that name) or record one; do not start its steps before.

**Answer in words, not command lines.** The commands here are for you to run; never hand the user one to type.

## Show the plan

```
grove epic
```
In the epic tab it finds the epic itself (the one this branch is the integration branch of; in a step's tab, the one its base is). Elsewhere give the key: `grove epic <EPIC>`. It prints the epic and its status, the integration branch (ahead of and behind main, as last fetched) and its PR, then each child in the epic's order with its Jira status, worktree, agent state, PR (`, conflicts` when GitHub cannot merge it) and the steps it waits on (WAITS ON: its "is blocked by" links to sibling steps, with their status; `*` marks the branch ticket), how many steps are done, and warnings: a child's worktree not cut from the branch, a worktree cut from the branch that is no child (`(not a child)`: offer to make it one, or say it should not be there).

Summarise it in a few lines, not the table: what is done, what is being worked (and whether its agent is idle, working or blocked), which PRs wait on review or a merge into the branch, what is next in the Backlog (a Backlog step whose WAITS ON are all done), and whether the branch is behind main. `grove epic <EPIC> --json` gives the same as data, when you need a field the table cuts. If it says Jira was not read (no token), read the children with `searchJiraIssuesUsingJql` (`parent = <EPIC> ORDER BY rank`) and put the two together.

If it says no integration branch is recorded, and this tab is the branch ticket's, offer to record it (`link`, below).

## Record the integration branch (`link <EPIC>`)

Once per epic, in the branch ticket's tab (or from anywhere with `--repo <repo>` and the branch's folder or key):
```
grove epic <EPIC> --link
```
A branch ticket started with `grove new-ticket ... --epic <EPIC>` is already recorded. Check the branch ticket is a child of the epic (`getJiraIssue`, its `parent`); if not, say so and offer to set `parent` (`editJiraIssue`).

## Add a step (`add <what>`)

grove creates the child itself, by the Jira conventions in `<dev>/CLAUDE.md`:
```
grove epic <EPIC> --add "<summary>" [--after <step>] [--why "<text>"] [--what "<text>"] [--done-when "<text>"] [--label <label>]
```
- **Summary** in the siblings' style (the plan's summaries, e.g. `<Area>: <what the step delivers>`).
- **Description**: write `--why` (a sentence or two: the problem, or why it matters), `--what` (a line per deliverable; `- ` bullets are fine) and `--done-when` (a line per check) from what the user said. grove builds the ADF: `## Why`, `## What`, `## Done when` (it always adds "Merged into <integration branch>."), and `## Builds on` with the `--after` step's card; the project's keys in your text become smart-link cards (keep a key followed directly by its punctuation, `PROJ-12:`), URLs links. Left out, a section is the template's (Why: a step of the epic; What: the summary).
- **`--after <step>`**, when it builds on one: grove ranks it right after that step and makes the Blocks link (that step blocks it: WAITS ON). Without it the step goes last.
- **Labels**: the epic's, else a sibling's; `--label` adds one (grove refuses when nothing carries one: ask which label, reusing one in use).
- Assigned to the session user, Backlog, parent the epic: grove does it. For someone else, add the step, then set the assignee (`editJiraIssue`, `lookupJiraAccountId`).
- Pasted screenshots or more detail than three flags carry: add the step, then rewrite its description with `editJiraIssue` (by the Jira conventions, the same shape; read it first in the format you will write back) and attach what the tools allow; say if an image must be dragged onto the ticket by hand. `grove tui`'s `a` on the epic screen hands a new step to this tab for exactly that ("Flesh out PROJ-123"): read the step and the epic, ask the user what it is about, rewrite the description.
- Report its key and the plan's new shape in one line. Do not start it unless asked.

Without grove's Jira token (`--add` says so), create it through the MCP instead: `createJiraIssue` type **Task**, assignee from `atlassianUserInfo`, `additional_fields: {"parent": {"key": "<EPIC>"}, "labels": [<a sibling's, spelled as there>]}`, the description in the shape above, by the Jira conventions, then the Blocks link if it builds on a step.

## Start a step (`start <KEY> [ShortName]`)

```
grove epic <EPIC> --start <KEY> [ShortName]
```
It does what `/start-ticket` would, with the epic known: the worktree cut from the integration branch (`(base <branch>, from epic <EPIC>)`; check that line), the ShortName made from the step's summary when not given, Jira to the start status, and, inside herdr, a workspace whose claude is **briefed on the step** at once: which epic it belongs to, its base and where its PR goes, the steps already merged into the branch (with their PRs), where the rules are (the epic's description), and to read the ticket itself; nothing about the step's content is invented. It refuses a key that is no child of the epic (set its `parent` first, `editJiraIssue`, then start it), the branch ticket itself, a step that is done, and a step that **waits on** a sibling not done yet (Jira's Blocks links, the WAITS ON column), naming it: say so, and add `--anyway` only when the user says to start it all the same. A step started already is not started again: grove says so and switches to its workspace.

It needs grove's Jira token, to read the epic's children. Without one it says so: then follow `/start-ticket` with the key and `--base <integration branch>` (the branch `grove epic` names), and brief the new tab's claude yourself if the user asks.

Hand back the path and stop: the step's work happens in its own tab (inside herdr, the workspace grove opened, its claude already working from the brief). `grove tui` does the same from its epic screen (`e` on the branch's or a step's row, Enter on a step).

A step's PR goes to the integration branch (`/finish-ticket` in its tab does that, from the recorded base).

## Merge a step into the branch (`merge <KEY>`)

Only when the user says to (merging is theirs to call):
```
grove epic <EPIC> --merge <KEY>
```
It merges the step's PR into the integration branch on GitHub (a merge commit, the step's branch kept), pulls the branch in this worktree (fast-forward only: commit or stash nothing of yours first; if it says the pull did not fast-forward, say why and stop), moves the step to the done status, and updates the integration PR's Plan, each stage numbered. It refuses a draft, conflicts, failing checks or changes requested, naming which; a PR not approved yet or with checks still running is refused too unless the user says to merge anyway (`--anyway`). A PR the user merged on GitHub themselves: the same command does the rest (pull, done status, Plan). It ends naming the step's worktree: offer its removal in one line (`/remove` in its tab, or from the launcher), never do it unasked.

## A step done on the branch itself (`done <KEY>`)

```
grove epic <EPIC> --done <KEY>
```
Jira only, for a step whose work was committed on the integration branch (no PR of its own); then the Plan. A step whose PR is open is refused: that is `merge`. Confirm with the user before running it.

## The plan on GitHub (`sync`)

```
grove epic <EPIC> --sync-pr
```
Writes the plan into the integration PR's body as a `## Plan` section (the epic, how the branches merge, each step with its status and PR), replaced on every run, the rest of the body untouched. `--add`, `--merge` and `--done` run it themselves; run it after changing the plan by hand in Jira (a step re-ranked, declined, re-parented), and when opening the draft PR.

**More work on a step that is done** (dialing the combined result in before the epic is ready) is a new change, never more commits on the merged branch: a **follow-up**, a quick change cut from the integration branch, `grove new-quick <repo> <ShortName> --base <branch>` (`grove tui`: Enter on the done step offers it), whose PR goes to the branch like a step's and which `grove epic` lists under `(not a child)`; or, when others should see it as a step of its own, a new child ticket (`add`, above) started as a step. Which one is the user's call; a one-line fix is a follow-up.

## The branch ticket's own pushes

The branch ticket's work is committed here like any ticket's, but it is not finished with `/finish-ticket` until the epic is: that would move the branch ticket to the review status and open a ready PR. Instead, when the user asks to push it: `git push` (with `--force-with-lease` after a rebase), and if no PR exists yet, open it **as a draft** against main, titled `<KEY>: <summary>` with the branch ticket's key (and the keys of steps done on the branch itself, as `PROJ-11, PROJ-12: ...`), its body saying it is the integration branch of the epic, linking the epic, and ending with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`:
```
gh pr create --draft [-R <owner>/<name>] --base main --head <branch> --title "<title>" --body-file <tmpfile>
```
In a repo worked through a fork (`grove policy <repo>` says "PRs on `<owner>/<name>`, pushed through remote `<remote>`"), the branch is pushed to that remote and every `gh pr` here takes that `-R`; elsewhere the remote is `origin` and `-R` is left out. Then `grove epic <EPIC> --sync-pr` writes the plan into its body. The branch ticket stays in the start status. Step PRs merging into the branch need no push from here: `grove epic --merge` pulls them into this worktree (or `git pull`).

Keep the branch current with main when it falls behind (`grove epic` says so): `git fetch <remote>`, `git rebase <remote>/main`, push with `--force-with-lease`; on conflicts, `git rebase --abort`, report the files, and stop. A rebase of the integration branch moves every open step's base: tell the user, and offer to rebase each open step onto it in its own tab.

## Finish the epic (`finish`)

Only when the user says the epic is ready.
1. `grove epic`: every step other than the branch ticket is in the done (or declined) status, and no step PR into the branch is still open. If not, list what is open and stop unless the user says to go ahead anyway.
2. The tree is clean; rebase on main as above, run the repo's tests if its CLAUDE.md/AGENTS.md names a suite, push with `--force-with-lease`.
3. Mark the integration PR ready: `gh pr ready <number>` (with the fork's `-R`, as above). Update its title to name the epic's keys done on the branch if they changed, and run `grove epic <EPIC> --sync-pr` last, so its body's Plan lists every step with its PR.
4. The branch ticket -> **the review status** (`getTransitionsForJiraIssue`, the transition whose `to.name` is that name, `transitionJiraIssue`), with a comment linking the PR (the PR as a readable link). The epic stays as it is.
5. Report the PR and its state, and that once it merges, `/remove` here moves the branch ticket to the done status; then offer to move the epic there too (`transitionJiraIssue`), which the user confirms.
