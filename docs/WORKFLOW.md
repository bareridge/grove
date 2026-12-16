# The ticket workflow

How a ticket moves from the backlog to a merged PR with grove, what each command does, and how to get unstuck. The layout and rules are summarised in the [README](../README.md); this page is the detail.

## The model

Each repo under `<dev>` (`C:\dev`, `~/dev`) has a **base clone** at `<repo>\main`. It is checked out to `main`, only ever fast-forward pulled, and never edited. It exists to be the clean, current copy: worktrees are created from it, merge checks compare against it, and anything scheduled (a daily job, a shared dev server) runs from it so it always runs merged code.

A **worktree** is a second working directory attached to the same repository. Git supports any number of them, each on its own branch, sharing one object store. Here every ticket gets one at `<repo>\PROJ-123-ShortName`, on a branch of the same name. When the PR merges, the worktree and branch are deleted.

A **Claude Code session** is opened in exactly one worktree. The session that creates a worktree does not do the ticket's work; it hands over the path and stops. That keeps each agent's context to one ticket and makes it obvious which session changed what.

### Two environments, one workflow

Everything on this page happens the same way in both environments, because both run the same `grove` command: an editable install of the engine in the pack's `grove/` submodule (README, "Setting up a new machine"). Only the paths differ.

| | Windows (`C:\dev`) | WSL (`~/dev`) |
|---|---|---|
| Run a command | `grove <command>` from any shell (`%USERPROFILE%\.local\bin\grove.exe`) | `grove <command>` (`~/.local/bin/grove`) |
| Machine setup | `grove setup status / install` (capture: `GROVE_PACK=<pack> uv run grove setup capture` in a worktree of the engine) | the same |
| Backups of live edits that `install` replaces | `%USERPROFILE%\.grove\backups\<timestamp>\`, the 5 newest kept | `~/.grove/backups/<timestamp>/`, the 5 newest kept |

The commands: `new-ticket` (`--no-code` for a no-code ticket), `new-quick` (both `--from-branch` to continue a change pushed from another machine), `handoff`, `publish` (and `publish-quick`), `new-review`, `remove` (also by its older names `remove-ticket`, `remove-quick`, `remove-review`), `add-repo`, `tickets`, `board`, `holders`, `policy`, `setup`, and `ui`, an interactive menu over them (`grove --help`). Jira moves from the shell only when `JIRA_EMAIL` / `JIRA_API_TOKEN` are set; the skills pass `--no-jira` and use the Jira MCP the pack names. GitHub issues (a repo whose tracker is GitHub Issues, see [Trackers](#trackers)) are read and closed with `gh` from either.

### Inside herdr

[herdr](https://herdr.dev) is a terminal workspace manager for coding agents. When grove runs in a herdr pane (herdr sets `HERDR_ENV=1` there) it uses herdr for the agent tabs; grove still owns the worktrees, and herdr only opens and closes workspaces and panes. Outside herdr none of this happens, except `grove board`, which reads herdr from any shell (below).

- `new-ticket` / `new-quick` / `new-review` add a step after the worktree is ready: open a herdr workspace labelled `<folder> (<repo>)` with its shell in the worktree, without switching to it, and start claude there (`herdr agent start`). In a new folder Claude Code first asks whether to trust it, so claude usually reports as waiting at a prompt: answer it in that workspace. If herdr does not answer, the command warns and prints the usual open-a-tab line; the worktree is ready either way.
- `remove`, after the merge (not for a review) and clean checks, closes that workspace, plus any other herdr pane whose processes work inside the worktree (a tab opened there by hand), instead of stopping processes. It closes nothing while an agent there is working or blocked on a prompt, or while one of those panes is outside the workspace, unless `--close-holders` is given. On Linux, a process still holding the folder whose environment has that workspace's exact `HERDR_WORKSPACE_ID` is part of the agent's session (an MCP server helper that outlived it, say): it is stopped like the agent (SIGTERM, then SIGKILL after a few seconds), with a line saying so. A process without that marker, or whose environment cannot be read, is not. Anything still holding the folder after that goes through the usual holder check (step 4 of Remove). Run from inside that workspace (the worktree's own agent tab), it checks everything now and leave the closing to the reaper (see [Removing from inside](#removing-from-inside-the-worktree)): it waits until the agent in the pane that ran the command has finished its turn (not `working` or `blocked` on two reads in a row, at least 5 seconds on), so the skill can still move the ticket and report, then closes the workspace and removes the worktree. The user does nothing more.
- `grove board` lists every open worktree with where it is open in herdr (its workspace id, or `workspace/tab` for a tab opened by hand), the state of the agent there that most needs attention (`blocked`, `working`, `done`, `idle`), and for a ticket its status and summary in the repo's tracker (Jira, or the GitHub issue's open/closed); for a review checkout, its PR's state and title. It only reads herdr, so it works from any shell while a herdr server is running, not just from a herdr pane.

The Windows herdr can also show WSL, as a saved SSH machine ([setup](../README.md#wsl-in-the-windows-herdr)). WSL keeps its own herdr server; a pane on the WSL machine is a WSL shell with `HERDR_ENV=1`, so WSL's `grove` there opens and closes workspaces on the WSL server exactly as above, and they appear under WSL in the sidebar. Every command in a pane talks to the server that owns that pane, never the one selected in the sidebar: start and remove a WSL ticket from a WSL pane (a launcher workspace in `~/dev` on the WSL machine), a Windows one from a Windows pane. Workspace and pane ids (`w3`, `w3:p1`) are per server, so the same id can exist on both.

herdr gives no working directory for a workspace, so grove recognises its own by that label: renaming the workspace in herdr detaches it from grove (it then counts as a hand-opened tab). Which pane is in which worktree comes from `herdr pane process-info`, the real working directories of each pane's processes.

The skills (`/start-ticket`, `/finish-ticket`, `/remove`, `/start-review`, `/review-pr`, and `/remove-ticket`, `/remove-review`, older names of `/remove`) are one set of files installed into both environments' `~/.claude`. The two environments share nothing at runtime: separate clones, worktrees, `config.json`, GitHub logins and Claude Code memory. A repo is worked on in one of them (the one whose `config.json` lists it), so a ticket never has worktrees on both sides. `grove.py` is one code path on every OS. What differs is left to dependencies (psutil finds and stops the processes that hold a folder, colorama turns on colour in a Windows console); a worktree's `.venv` is built by uv, the same way on every OS; the dev folder is the one holding the pack's repo; `CLAUDE.md` is one file. The one exception is git's `core.autocrlf`, `true` on Windows and `input` elsewhere ([README](../README.md) says why).

## 1. Start

```
/start-ticket <repo> PROJ-123 [ShortName]
grove new-ticket <repo> PROJ-123 ShortName
/start-ticket <repo> GH-12 [ShortName]
grove new-ticket <repo> GH-12 [ShortName]
```

`PROJ-123` is a Jira ticket; `GH-12` is issue #12 in a repo tracked in GitHub Issues (`#12` and `12` work too). The repo's tracker decides which it takes, and a key from the other one is refused. For a GitHub issue `grove` first reads it with `gh`: a closed or unreadable issue is refused, and without a ShortName it makes one from the issue title.

Both do the same five steps. The skill calls `grove new-ticket` with `--no-jira` and does the Jira transition itself through the Jira MCP, which needs no API token.

1. **Pull the base clone**, fast-forward only. Refuses if the base is not on `main` or has uncommitted changes. Fix the base by hand; never work around it.
2. **Add the worktree and branch:** `git worktree add C:\dev\<repo>\PROJ-123-ShortName -b PROJ-123-ShortName main`. If a local branch of that name already exists (a ticket being resumed), it is attached instead of created.
3. **Install dependencies** the worktree cannot get from git, as the repo's worktree setup says: grove's built-in defaults, then the profile `config.json` chooses (`profiles/<name>.json`), then `config.json`'s own `worktree` section ([README: Worktree setup](../README.md#worktree-setup); `grove policy` shows the result and where each value came from):
   - Any repo with a Python project: the worktree's own `.venv`, built by uv. `pyproject.toml` with `uv.lock`: `uv sync`. Otherwise `requirements.txt`: `uv venv` then `uv pip install -r requirements.txt`. The Python is the repo's pin (`.python-version`, or `requires-python` in `pyproject.toml` or `uv.lock`), else the version of main's `.venv` (read from its `pyvenv.cfg`), so the worktree runs like main; it prints which. uv installs from its cache with hardlinks: for a large repo (requirements.txt, about 23,000 files) a few seconds and a few MB of its own disk once the cache is warm. The `.venv` is a gitignored folder in the worktree and goes with it. Without uv it warns, prints the commands to run later, and carries on.
   - Any repo: `.env` is copied from the base clone when it has one, and a repo with a `package.json` gets `npm ci` when it has a `package-lock.json` (it installs exactly the lockfile and never rewrites it, so the new worktree starts clean), else `npm install`.
   - The profile's or `config.json`'s `copy` files, from the base clone (a gitignored `common\constants_dev.py`, say), and then its `run` commands in the worktree.
   - A repo whose projects resolve data and credential paths to the base clone at runtime needs nothing more.
   - Last, grove lists the small gitignored files the base clone has that the worktree lacks, and where to add one to `copy` if the worktree needs it.
   Both then print `Data and caches stay in main\; see the Data lives once rule.` Gitignored data, caches, run outputs and `*.local.json` credentials exist once, under `main\`, and are never copied or linked into a worktree. Before running anything from a worktree that reads `data/` or `out/`, check the project resolves those paths to `main\` (the repo's own CLAUDE.md says how).
4. **Jira to the start status** (`pack.json`'s `jira.statuses`; built in: In Progress). The skill does it through MCP (`grove` too, with the Jira variables set). A GitHub issue has no such step; `grove` prints its title and URL.
5. **Print the path**, on a line of its own.

ShortName is 2-4 PascalCase words, hyphen-joined, letters, digits and hyphens only, at most 40 characters. If you omit it in `/start-ticket`, the skill derives one from the Jira summary (`grove` derives it from a GitHub issue's title) and tells you what it chose.

Then open a dedicated agent tab in that folder and run `claude` there. Inside herdr, the workspace `new-ticket` opened already has it.

## 2. Work

Ordinary development in the worktree. Commit as you go. The repo's own CLAUDE.md or AGENTS.md governs tests, style, and what runs where.

Things that trip people up:

- Gitignored state that lives only in the base clone (page image caches, run records, `config.json`) is not in the worktree and should not be copied there. The repos that need it resolve the path to `main` themselves.
- `grove tickets` lists every worktree across every repo. If the list is long, something is not being cleaned up. `grove board` adds each one's herdr agent state and ticket status.

**On another machine.** A change moves between machines through origin, never as a process or a folder. On the machine it was worked on, `grove handoff` (in the worktree, or `grove handoff <repo> <folder>`, with `--note "<what is left>"`) checks the worktree is clean and the branch pushed, refuses otherwise, and prints the command for the other machine: `grove new-ticket|new-quick ... --from-branch`, with `--agent <kind>` when the worktree's agent (OpenCode, say) is not the default one. Run there, it checks out the pushed branch, tracking it, and briefs the new agent with the branch's commits and the note. Leave the first worktree idle; once the work goes on elsewhere, remove it with `--force` (its commits are on origin). Grove names no machine: the person, or grove-mobile, carries the command across (`grove handoff --json`).

## 3. Finish

```
/finish-ticket
```

Run from inside the worktree, when you are ready for review.

1. Confirms the session is in a worktree, not in `main`, and that the tree is clean. Uncommitted changes stop it; it will not commit on your behalf.
2. `git fetch origin` then `git rebase origin/main` (or `origin/<base>` for a change started with `--base`; `git config --get branch.<name>.grove-base` says which). Conflicts abort the rebase and stop.
3. Runs the repo's test suite if the repo's docs name one.
4. Pushes the branch (`--force-with-lease` if it was pushed before the rebase).
5. Opens the PR with `gh pr create`, against main or the recorded base, titled `PROJ-123: <summary>` (or `GH-12: <summary>`) where the summary is the Jira summary or issue title tightened to one line. The body says what changed, why, and how it was tested, links the Jira ticket or starts with `Closes #12` for a GitHub issue (so merging closes it), and ends with the Claude Code attribution line.
6. For a Jira ticket, moves it to the review status (`grove policy` names it: built in In Review, or the pack's own), and adds the PR link as a comment. A GitHub issue stays open until the PR merges.

Review and merge happen on GitHub as usual.

## 4. Remove

```
/remove                         grove remove                         (in the worktree's own tab)
/remove <repo> PROJ-123          grove remove <repo> PROJ-123          (from the launcher)
```

One command removes every kind of worktree grove makes, and what it does follows from the folder: `PROJ-123-*`, `GH-12-*` and `quick-*` as below, `review-PR<N>` as in [Reviewing a PR](#reviewing-a-pr). With no arguments it takes the worktree it runs in; with `<folder>` alone, one of the repo it runs in. `<folder>` is the folder's name or its start (`PROJ-123`, `GH-12`, `quick-<ShortName>`, `review-PR<N>`); a bare number is refused, since it could be an issue or a PR. `remove-ticket <repo> <key|quick-ShortName>`, `remove-quick <repo> <ShortName>` and `remove-review <repo> <N>` are the same command by its older names.

Run from the launcher, or from the worktree's own agent tab. Windows will not delete a directory that is some process's current directory, and that includes the shell you are typing in. Linux will, but leaves that process (usually an agent tab still open there) working in a deleted folder, so `grove remove` applies the same rule. It checks for holders before it touches anything: every process's working directory, read with psutil on any OS. From outside the worktree it removes it now (the steps below); from inside it, it does the checks now and removes it once the tab closes ([below](#removing-from-inside-the-worktree)).

1. Finds the one worktree folder matching `PROJ-123-*` (or `GH-12-*`). Two matches is an error; give the whole folder name.
2. Checks the branch is merged: a merged PR for it on GitHub, or the branch is an ancestor of `origin/main` (for a change started with `--base`, of that branch or of main). Squash merges are not ancestors, which is why the PR check comes first. Refuses otherwise unless `--force`.
3. Refuses a dirty worktree unless `--force`.
   Inside herdr it then closes the worktree's herdr workspace and panes (see [Inside herdr](#inside-herdr)).
4. Lists every process whose working directory is inside the worktree, or that runs a program from it (the worktree's `.venv` python started from elsewhere, which on Windows keeps its files from being deleted), with its parent so you can tell which tab it is, and stops if there are any. `--close-holders` stops them instead, children before their shells, and waits for the folder to come free. Only claude, node, bash, sh, zsh, powershell, pwsh, cmd, conhost (with or without `.exe`, any case) and ssh tunnels with no client connected are ever stopped; anything else is named and refused. The shell running `grove` itself is marked `(runs this grove)` and never stopped: when it holds the worktree (a PowerShell started there keeps it as its working directory after `cd` elsewhere), the command counts as run from inside. Outside Windows a shell gets SIGHUP first, as when its terminal closes: an interactive bash ignores SIGTERM. A Claude Code session that gets stopped this way resumes with `claude --resume`.
5. `git worktree remove` (the worktree's own `.venv` goes with it), `git worktree prune`, `git branch -D`, then fast-forward pulls the base clone. A worktree made before worktrees had their own venv has `.venv` as a link to main's venv (a junction on Windows, a symlink in WSL): that link is removed by itself first, with `os.unlink`, which takes the link and never what it points to, so main's venv is never followed.
6. Moves the Jira ticket to Done. The skill does this through the Atlassian MCP connector; `grove remove` does it itself when `JIRA_EMAIL` and `JIRA_API_TOKEN` are set, and `--no-jira` skips it. For a GitHub issue `grove` checks it with `gh` instead: closed by the PR's `Closes #12` is the normal case; still open after a merge, it closes it with a `Closed by #<PR>, merged.` comment; a branch removed unmerged with `--force` leaves it open.

`--force` discards the branch. Only use it when you mean that. `--close-holders` ends the tab or orphan holding the folder; nothing of yours is lost beyond the live view.

The ticket goes to Done here because the merged PR is the finished work. If the ticket still has follow-up work, say so and it stays where it is. It can also go to Done on its own (asked to close a ticket, the agent moves it and leaves the worktree), and an agent runs `/remove` only when asked: closing a ticket is not a request to remove its worktree.

### Removing from inside the worktree

`/remove` (or `grove remove`, no arguments needed) run in the worktree's own tab saves the hop to the launcher. The command counts as run from inside when its working directory is in the worktree, or that of a process in the chain running it is (the agent, its shell: the `(runs this grove)` rows), or, inside herdr, when it runs in the worktree's workspace.

1. Every check runs now, as from outside: the folder, merged (or `--force`), clean (or `--force`), and inside herdr the agents and panes in the worktree (as [above](#inside-herdr), except the pane running the command). A refusal touches nothing and starts nothing. It also refuses when `grove` itself runs from inside the worktree (its python or `grove.py` is there, as in an engine worktree's `.venv`): it would hold the folder itself.
2. The tracker step runs now: the GitHub issue closed with `gh`, or Jira -> Done when `JIRA_EMAIL` / `JIRA_API_TOKEN` are set and `--no-jira` is not given (the skill passes `--no-jira` and moves it through MCP after `grove` succeeds).
3. `grove` starts a detached reaper (`grove _reap`, not in `--help`: this `grove.py` with the same Python, working directory the base clone, no console window, its own session or process group, out of the parent's job where Windows allows it) and exits 0, saying the worktree is removed once this tab closes. Nothing is stopped: other processes in the worktree are listed, and the reaper waits for them too.
4. The reaper records the worktree's `HEAD` commit and checks `grove holders` on the folder every 2 seconds (every 10 after the first ten minutes). Inside herdr it first closes the worktree's workspace, once the agent there is idle. When nothing holds the folder it checks again: the same `HEAD`, and still clean unless `--force` was given. If not, it leaves everything as it is and says why in its log. Otherwise it does what `remove` does from outside: `git worktree remove`, `prune`, `git branch -D` (for a review, the leftover review branches), and a fast-forward pull of the base clone (skipped, with a log line, when the base clone is not clean on `main`). After 12 hours still held, it gives up and logs that.

While it waits, `~/.grove/pending/<repo>-<folder>.json` holds its job, and `grove tickets` and `grove board` show the worktree as "removal pending". Its log is `~/.grove/logs/<repo>-<folder>.log`. The same command again from inside says a removal is pending and starts no second reaper. From outside it works as it always did: it removes the worktree now (stopping the waiting reaper first) or, after a reboot ended the reaper, finishes the job.

## Ticketless changes

A change gets a ticket when someone else needs to see it: anything users will notice, work spanning days. Asking for a ticket for every typo or one-line fix is noise, so a change without one is a **quick change**: its own worktree and (by default) PR, in any repo, removed after it lands like a ticket's. There is no permanent or long-running branch; a day of small changes is a series of quick changes.

Whether a repo takes tickets at all, and from where, is a setting too: `"tracker"` on its entry (see [Trackers](#trackers)) with `"defaultChange"` (`ticket` or `quick`) for what a new change is unless asked otherwise. A repo with no tracker (often the pack's own) has quick changes only; the new-ticket command refuses it. `"scope"` (`work` or `personal`) records whose repo it is. Which repos may skip review is a setting, `"directPush": true` on the repo's entry in the developer's `repos.local.json` (the pack's `repos.example.json` sets where it starts true). A repo with `"protected": true` never skips it, whatever `directPush` says: every change there, ticket or quick, is a PR, and `grove publish` refuses; the real guard is GitHub, where its main is a protected branch. `"autoReview": true` is the other side of review: when a teammate asks for your review of a PR in that repo, `grove tui` (inside herdr) checks it out and starts its claude on a second look with `/review-pr`, which ends by asking whether to post an approval, a request for changes or a comment. It is a personal choice, so it belongs in your `repos.local.json` (for a repos.json repo, an override): `grove policy work-app --set autoReview=true`.

### Quick worktrees

The ticket flow without Jira, for a micro change: a typo, a one-line fix, a config tweak, a small refactor.

```
/start-ticket <repo> quick <ShortName>        grove new-quick <repo> <ShortName>
/finish-ticket                                (PR title has no key)
/remove                                       grove remove                  (in its tab; or <repo> quick-<ShortName>)
```

It lives at `C:\dev\<repo>\quick-<ShortName>` on a branch of the same name, cut from main, with the same dependency setup, the same Data lives once rule, and the same merged/dirty/open-tab checks on removal. Nothing touches a tracker. If it grows into something others should see, create a ticket and mention its key in the PR.

**Skipping the PR.** In a repo with `directPush` (and not `protected`), when a quick change is genuinely trivial or nobody else needs to look at it, `grove publish-quick <repo> <ShortName>` (or asking `/finish-ticket` to push straight to main) rebases it on `origin/main`, pushes it to `main`, and pulls `main\`. `grove remove` then cleans up as usual, since the branch is now part of main. The PR stays the default. Whether a push to main deploys anything is the repo's own business; its CLAUDE.md says.

**No-code tickets.** Some tickets are not code at all: checking a domain's DKIM/SPF/DMARC records, limiting an Entra app to its users, a vendor's settings. In a repo whose policy names a `ticketsFolder` (`tickets`, say), such a ticket starts with `/start-ticket <repo> PROJ-123 <ShortName> no-code` (`grove new-ticket ... --no-code`, or `n` in `grove tui`, which asks code or no-code). It is an ordinary `PROJ-123-ShortName` worktree and branch; grove adds `tickets/PROJ-123-ShortName/README.md` (ticket link, Confluence page, status, what, done when, a dated log) and briefs the new claude: do the work, asking before changing anything outside the repo; keep the log; record it in the ticket as comments (through the Jira MCP); keep the topic's Confluence page current, by the conventions in `<dev>/CLAUDE.md` (from the pack's `dev/conventions.md`). `/finish-ticket` then pushes the notes straight to main (`grove publish`, no PR) in a `directPush` repo unless you ask for a PR, and moves the ticket by where the work stands: left in the start status when done (`/remove` moves it to the done status), the review status when it waits on someone. `grove remove` takes the worktree away as usual. A code ticket never skips its PR.

## Reviewing a PR

Someone else's PR gets a checkout of its own, the way a change gets a worktree: one review = one checkout = one agent session.

```
/start-review <repo> <N>          grove new-review <repo> <N>       (from the launcher)
/review-pr                        (in the checkout's own tab)
/remove                           grove remove                      (in that tab; or <repo> review-PR<N>)
```

`new-review` reads the PR with `gh` (and warns if it is merged or closed), pulls the base clone, fetches `refs/pull/<N>/head` (a fork's PR too) and adds `C:\dev\<repo>\review-PR<N>` with `git worktree add --detach` at that commit: **no local branch**. Dependencies are set up as for a ticket (`npm ci` with a lockfile), except `uv sync --frozen` instead of `uv sync`, so `package-lock.json` and `uv.lock` stay exactly as the PR has them. Inside herdr it opens a workspace labelled `review-PR<N> (<repo>)` with claude in it. Run again for the same PR, it moves the checkout to the PR's current head (refusing if tracked files were changed) and lists the commits pushed since, or says the PR was rebased; if the PR changed `package-lock.json`, `requirements.txt`, `pyproject.toml`, `uv.lock` or `.python-version`, the dependencies are installed again.

**A review checkout is read-only.** Nothing there is edited, committed or pushed. Changes are asked of the author on the PR; a fix of your own is a ticket or quick change of its own.

`/review-pr` is the review itself, a playbook run in the checkout: the change against main file by file and how behaviour differs; each claim verified by running code (a function extracted into a scratch script, SQLite `:memory:` or a temp database, a throwaway copy, a stubbed client) rather than assumed; the changed code compiled and the folder's existing tests run. Nothing live (APIs, production databases, shares, real jobs) and nothing posted to the PR unless the user asks. It ends with a one-line `GREEN LIGHT` or `CHANGES NEEDED`, the reasons ranked by risk, what could not be verified, and a paste-ready approval or request-changes comment.

`remove` on a review checkout needs no merge: the review is done when the reviewer says so. It refuses a checkout with changes unless `--force`, and refuses while something holds the folder (the same holder check and herdr handling as for a change, with `--close-holders`), touching nothing. Run in the checkout's own tab, it checks now and removes the checkout once the tab closes, as [for a change](#removing-from-inside-the-worktree). Then `git worktree remove` (with the checkout's own `.venv`; an older checkout's `.venv` link to main's venv is removed by itself first, so main's venv is never followed) and `prune`, then `git branch -D` for any review branch left over: `pr<N>`, `pr-<N>`, `review-PR<N>`, or any local branch whose tip is the PR's head commit (all on GitHub at the PR anyway), never main and never one checked out in another worktree. No tracker moves. A hand-made review folder named `review-PR<N>` is removed the same way, and a leftover branch with no folder is deleted alone.

`grove tickets` and `grove board` show each review checkout with its PR's state (open, draft, approved, changes requested, merged, closed), and note when the PR has commits the checkout lacks.

## Shared and local repos

Each developer keeps their own list of repos, in each environment: `repos.local.json` in the pack's base clone, never committed. It holds a full entry per repo, its `url` and policy (`scope`, `tracker`, `defaultChange`, `directPush`, and optionally `autoReview`): the team's repos they work on and any of their own (a personal project, an experiment). Nobody else's list changes when theirs does, and no PR is needed.

```json
{
  "repos": [
    { "name": "work-app", "url": "https://github.com/acme/work-app.git", "scope": "work", "tracker": {"type":"jira","project":"PROJ"}, "defaultChange": "ticket", "directPush": false },
    { "name": "team-pack", "url": "https://github.com/acme/team-pack.git", "scope": "work", "tracker": null, "defaultChange": "quick", "directPush": true },
    { "name": "my-project", "url": "https://github.com/me/my-project.git", "scope": "personal", "tracker": {"type":"github","repo":"me/my-project"}, "defaultChange": "ticket", "directPush": false }
  ]
}
```

`repos.example.json`, committed in the pack, is where a list starts: the team's repos and their usual policy. grove writes a missing `repos.local.json` from it (on a new machine, `grove setup install` or the first command that needs the repos; or `grove policy --init-local`). It sets nobody's policy otherwise: changing it is a PR that only changes what a new machine starts from.

`repos.json`, committed in the pack, is for entries the team decides to share, the same for everyone and changed only by PR. It is often empty. A repo it lists is known in every environment; an entry of the same name in `repos.local.json` overrides it key by key, in that environment only (`"directPush": true` for a repo you alone push to, an ssh `url`), and `grove policy` lists each overridden key beside its repos.json value. Only `"name"` is required in such an override.

`config.json`, beside them and never committed, holds the environment's profile and `"worktree"` section, and its `"repos"` list: the names of the repos worked with here (`["services", "team-pack", "my-project"]`). Without the list, every known repo is.

- `grove add-repo <repo> --tracker ... --scope ...` clones a new repo, writes its entry in `repos.local.json` and lists it in `config.json`. Run it again with flags, `grove policy <repo> --set key=value`, or `grove ui` (settings, `[e]`) to change the entry in place.
- `grove add-repo <repo> --share` opens the PR adding it to repos.json for everyone; `grove policy <repo> --set ... --share` proposes a change to a repos.json entry.
- `grove policy` and `grove setup status` show each repo's `FROM`: `repos.local.json`, `repos.json`, or `repos.json+local` (a repos.json repo overridden here).
- Before `repos.local.json` held the list, a developer's own repos were full entries in `config.json`'s list, and repos.json held every team repo. Such an entry still works (`FROM` `config.json`, with a note); `grove policy --init-local` moves it to `repos.local.json` and leaves its name in `config.json` (one marked `"off": true` is left out, so it stays off). It also fills in any key an entry lacks that repos.json used to give it, from `repos.example.json`: grove warns about such an entry until then.

## Trackers

Each repo's `"tracker"` (in its `repos.local.json` entry, or a `repos.json` entry as overridden there) says where its tickets live; `grove policy` shows it in short form, and `grove add-repo --tracker` and the `grove ui` policy editor take that form.

| entry | `grove policy` | Key and branch | Start | Finish | Remove |
|---|---|---|---|---|---|
| `{"type": "jira", "project": "PROJ"}` | `jira:PROJ` | `PROJ-123-ShortName` | Jira -> start status | Jira -> review status | Jira -> done status |
| `{"type": "github", "repo": "<owner>/<name>"}` | `github:<owner>/<name>` | `GH-12-ShortName` | issue must be open | PR body `Closes #12` | issue closed? else `gh issue close` |
| `null` | `none` | quick changes only | | | |

A team's repos usually use Jira (the pack's `defaultPolicy`), the pack's own repo none. A developer's own repo whose tasks live in its GitHub Issues gets `github:<owner>/<name>` in its `repos.local.json` entry. GitHub issues need nothing beyond the `gh` login PRs already use: no token, no MCP.

## Jira conventions

A team's conventions (its Jira site and project, issue types, labels, statuses, epics, how descriptions and comments are written, its Confluence space) are its pack's: `dev/conventions.md` in the pack, installed inside `<dev>/CLAUDE.md` in every environment at the engine's `dev/CLAUDE.md` include line. The status names for each role (start, review, done, declined) are `pack.json`'s `jira.statuses`, which `grove policy` and `grove info --json` show; the skills read them there and say a status by its role.

## Troubleshooting

**`grove new-ticket` says the base clone is on the wrong branch or is dirty.** Someone worked in `main`. Move the work to a worktree (`git stash`, then `grove new-ticket`, then `git stash pop` in the new folder) and put the base back on a clean `main`.

**`grove remove` stops with "Processes holding ...".** That is the check working. The table says what holds the folder: a `powershell` plus `claude` pair with the same `Parent` is an agent tab still open there; a lone `ssh` is a port-forward some tooling left behind; a `python` that `runs ...\.venv\Scripts\python.exe` is something started with the worktree's venv (a dev server, a test run) from another folder, which is not on the allowlist: stop it by hand. Close the tab, or re-run with `--close-holders`. `grove holders <path>` runs the same scan on its own.

**A worktree stays "removal pending".** Its reaper is still waiting for something in it: the last `held by` line of `~/.grove/logs/<repo>-<folder>.log` names it (a dev server started there, a second tab). Close that. If the log ends with why it left the worktree in place (a new commit or edits after the checks), look at the worktree, then remove it from the launcher. `grove tickets` says when the reaper is no longer running (a reboot): the same remove command from the launcher finishes it.

**`grove remove` fails with "Permission denied" anyway.** Something took the folder between the scan and the delete, or a holder is not on the allowlist and was named in the output. Close it and re-run. If `git worktree list` no longer shows the worktree, git unregistered it before the delete failed: run `grove holders` on the folder, close what it names, then finish by hand. The ssh tunnel can also be found by command line:

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*ssh*-L 127.0.0.1*' } | Select-Object ProcessId, CommandLine
```

Confirm nothing is connected to its forwarded ports (`Get-NetTCPConnection -OwningProcess <pid>` shows only `Listen` rows), then `Stop-Process -Id <pid>` and rerun `grove remove`. If git already unregistered the worktree before the delete failed (`git worktree list` no longer shows it), finish by hand:

```powershell
Remove-Item -Recurse -Force "C:\dev\<repo>\PROJ-123-ShortName"
git -C C:\dev\<repo>\main branch -D PROJ-123-ShortName
```

**`grove remove` says the branch does not look merged, but the PR merged.** `gh` may not be logged in, or the fetch failed. Run `gh auth status` and `git -C C:\dev\<repo>\main fetch --prune`, then retry.

**Claude Code refuses to run a deletion.** Its auto-mode permission classifier blocks `Remove-Item -Recurse`, `git branch -D`, and `Stop-Process` as destructive. That is expected; the agent will hand you the exact commands to paste. Note that the `!` prefix in the Claude Code prompt runs Git Bash, not PowerShell, so PowerShell commands go in a real PowerShell window.

**WSL: `git clone` or `git fetch` hangs with no output.** git is waiting for a username on a terminal it does not have: no credential helper answered. That happens when the helper is a script that is not on PATH in a non-login shell (the old `git-credential-gh-wsl`, which borrowed Windows' `gh.exe` token, lived in `~/.local/bin`). Run `gh auth login` and `gh auth setup-git` in WSL; the helper is then `gh` itself, by absolute path. `grove setup status` warns while the old helper is still configured.

**WSL: git fails with `not a git repository: .../C:/dev/...`.** The session is inside a Windows worktree under `/mnt/c`. WSL works only on its own clones under `~/dev`.

**A ticket needs to be resumed after its worktree was removed.** `grove new-ticket` with the same ticket and ShortName re-attaches the existing local branch if it is still there, or creates a fresh branch from `main` if it was deleted. If the branch only exists on GitHub, run `git -C C:\dev\<repo>\main fetch origin PROJ-123-ShortName:PROJ-123-ShortName` first.

**Two tickets need each other's changes.** Merge the first PR, then rebase the second worktree on `origin/main`. Do not branch one worktree from another by hand; when a programme really is a run of PRs that merge into one integration branch, start each feature with `--base` (below).

**A run of PRs on an integration branch.** Some work is too big for one PR and should not land on main piecemeal (a port of a whole pipeline: a dozen feature PRs). Start the integration branch as an ordinary ticket worktree (cut from main, its PR goes to main), then each feature with `grove new-ticket <repo> PROJ-123 Name --base <integration-branch>` (`/start-ticket ... --base <branch>`): the worktree is cut from `origin/<branch>`, or from the local branch of that name when it is only in its worktree beside the base clone so far; a branch that is neither is refused. grove records the base as `git config branch.<name>.grove-base`, which git deletes with the branch, and from then on `/finish-ticket` rebases on it and opens the PR against it (the body says so), `grove publish-quick` pushes to it, `grove remove` accepts the worktree once that PR merges (an ancestor of the base counts, and so does an ancestor of main once the integration branch has landed), and `grove tickets` / `grove board` show `(base <branch>)` beside the worktree. Without `--base` nothing is recorded and main is the base, as always.

**An epic: the run of PRs as a plan.** When that programme is a Jira epic (PROJ-200), the epic is the checklist: every step is a child Task, and a step identified but not started is created at once as a Backlog child. The integration branch is one child's, the **branch ticket** (PROJ-201), started with `grove new-ticket ... --epic <epic>` (or recorded later with `grove epic <epic> --link <branch>`): grove keeps it as `git config branch.<name>.grove-epic`. From then on a child of that epic started without `--base` is cut from the integration branch (grove reads its parent in Jira), and `grove epic <epic>` shows every child's status, worktree, agent, PR and the steps it waits on (its Jira Blocks links to siblings), and the integration PR. `grove epic <epic> --start <step>` starts a step from anywhere: cut from the branch, refused while a step it waits on is not done (unless `--anyway`), and its claude briefed at once on which epic it belongs to, its base, the steps merged there and where the rules are; `/epic start` runs it, and in `grove tui` the epic screen (`e` on the branch's or a step's row) shows the plan live and starts a step with Enter. A step is added with `grove epic <epic> --add "<summary>" --after <step>` (`a` on the epic screen, `/epic add`): grove creates the child Task in Jira itself, by the conventions, with a Blocks link from the step it follows, and the epic tab's claude can flesh it out with screenshots. A step is Done when its PR merges into the integration branch: `grove epic <epic> --merge <step>` (`m` on the epic screen) merges it, pulls the branch in the epic tab's worktree, moves the step to the done status and updates the plan in the integration PR's body (`--sync-pr`: a `## Plan` section listing each step, its status and PR, and the merge order, so GitHub shows how the branches merge); a step done on the branch itself, with no PR of its own, is `--done` (`d`). The epic and the branch are aligned but not the same thing: the epic is Jira's checklist, the branch is the combined result, and the result may need dialing in after every step is Done. That work is a **follow-up**: a quick change cut from the integration branch (Enter on a Done step in the epic screen, or `grove new-quick <repo> <ShortName> --base <branch>`), its PR into the branch like a step's, listed under the rule on the epic screen; something others should see as a step of its own is a new child ticket instead (`/epic add`). The branch ticket stays in the start status, and its PR a draft, until the epic is called ready, which is when every step is Done and the result satisfies the user; then the branch is rebased on main, the PR marked ready, and once it merges the branch ticket and the epic go Done. The integration branch's own tab is the **epic tab**: it does the branch ticket's work, previews the combined result (`grove serve`), and through `/epic` adds and starts steps and finishes the epic.
