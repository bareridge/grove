# grove

The worktree workflow engine: working tickets (Jira, or a repo's own GitHub Issues) and quick changes in parallel with git worktrees and Claude Code, one command for Windows, WSL / Linux and macOS.

**This repo is the engine, and holds no environment's details.** It is `grove.py` (the `grove` command), `grove_tui.py` (`grove tui`), the tracker-neutral Claude Code skills, the generic practice text installed as `<dev>/CLAUDE.md` and `<desk>/CLAUDE.md`, and its tests. What is one team's or one person's (their repos, Jira site and statuses, conventions, worktree profiles, tasks, logo) is a **pack**: a repo of their own that holds this engine as its `grove/` git submodule, pinned to an exact commit. Every grove runs the same engine; a change to it reaches a pack when that pack bumps its pin.

One change = one branch = one worktree = one agent session:

- Each ticket or quick change gets its own folder and branch, so two never share a working tree.
- The base clone of every repo stays on `main` and is never edited: a clean, current copy to branch from and to run scheduled jobs against.
- Each Claude Code session runs in exactly one worktree, so its context is that change and nothing else.
- Starting, finishing and removing a change are single commands, in a shell and as Claude Code skills, so the process is the same every time.

The full lifecycle, with what each command does and how to recover when something goes wrong, is in [docs/WORKFLOW.md](docs/WORKFLOW.md).

## The layout it lays down

```
<desk>/                         C:\desk, ~/desk
  CLAUDE.md                     the desk: the user's sessions that are no repo change (their queue, research, notes)
<dev>/                          C:\dev, ~/dev: the folder holding the pack's repo
  CLAUDE.md                     workflow rules Claude Code reads in every session under <dev>
  .gitignore_global             git's global excludes file (core.excludesFile)
  team-pack/                    the pack's repo
    main/                       its base clone; config.json and repos.local.json live here
      grove/                    this engine, a submodule: what the grove command runs
  work-app/
    main/                       base clone: main only, only ever pulled, never edited
    PROJ-123-ShortName/         one worktree per ticket, branch name = folder name
    GH-12-ShortName/            a GitHub issue's worktree, in a repo tracked in GitHub Issues
    quick-FixTypo/              a quick change: no ticket, still a PR
    review-PR401/               someone else's PR #401, checked out to review: detached, read-only
  grove/                        a worktree of the engine's own repo, for changing the engine
    main/
    quick-SomeChange/
```

The rules, one line each:

1. One change = one branch = one worktree = one agent session.
2. Every change gets a worktree, including tiny fixes.
3. Never edit files in a `main` folder, nor in a `review-PR<N>` checkout, nor in a pack's `grove/` submodule.
4. Worktrees are removed when their PR merges: from their own tab (removed once it closes) or from the launcher. An agent removes one only when you ask.

### Two environments

A Windows PC with WSL runs two environments that do not depend on each other, each with its own `<dev>`, clones, worktrees, `config.json`, skills, Claude Code memory, GitHub login and `grove` install:

| | Windows | WSL (Ubuntu) |
|---|---|---|
| Dev folder | `C:\dev` | `~/dev`, in the Linux filesystem (never `/mnt/c`) |
| Command | `grove` (`%USERPROFILE%\.local\bin\grove.exe`, installed with uv), from any shell | the same `grove` (`~/.local/bin/grove`) |
| Git line endings | `core.autocrlf=true` | `core.autocrlf=input` (a Linux checkout keeps LF) |
| Claude Code | `~\.claude` | `~/.claude` in WSL |

Each repo lives in one of them (the one whose `config.json` lists it); a worktree in one is invisible to the other. WSL uses nothing from Windows: git in WSL cannot use a Windows worktree (its `.git` file holds a `C:/` path), and `/mnt/c` is slow and has permission and file-watching problems. `grove.py` is one code path on every OS; what differs is left to its two dependencies (psutil finds and stops the processes that hold a worktree open, colorama turns on colour in a Windows console), and a worktree's Python environment is its own `.venv`, built by uv the same way everywhere. The one setting that differs by OS is git's `core.autocrlf` (below). A Mac or another Linux machine is set up like WSL.

## Packs

A **pack** is one environment's configuration: a folder (normally its own repo) holding what the engine reads but does not ship. The engine brings everything else.

| From the pack | From the engine |
|---|---|
| `pack.json`: the settings that would otherwise be one team's defaults in code (below) | `grove.py`, `grove_tui.py`, `pyproject.toml` |
| `repos.json` (entries shared by PR, often empty) and `repos.example.json` (the seed of each machine's `repos.local.json`) | `dev/CLAUDE.md`, installed as `<dev>/CLAUDE.md`: the practice, with the pack's conventions put in at its `<!-- grove: include dev/conventions.md -->` line |
| `dev/conventions.md`: the team's repos, Jira and Confluence conventions, inside the installed `<dev>/CLAUDE.md` | `desk/CLAUDE.md`, installed as `<desk>/CLAUDE.md` |
| `profiles/<name>.json`: [worktree setup](#worktree-setup) profiles | `dev/.gitignore_global`, installed as `<dev>/.gitignore_global` |
| `tasks/<repo>/<task>.<ext>`: [tasks](#grove-task) | `claude/skills/*/SKILL.md`, installed into `~/.claude/skills/` |
| the logo `pack.json`'s `"logo"` names | `windows/devdrive.ps1`, `wsl/sshd-herdr.conf`, `docs/` |

Local and never committed, in the pack repo's base clone: `config.json` (this machine's repo list, profile, worktree section, model, name) and `repos.local.json` (this environment's repos and their policy).

grove finds its pack in one place, in this order:

1. `GROVE_PACK`, a folder (for a trial, or an engine worktree: `GROVE_PACK=<folder> uv run grove ...`);
2. `~/.grove/pack`, a file whose first non-empty line is the folder (relative: to `~/.grove`);
3. the nearest folder at or above `grove.py`'s that has a `pack.json`: the pack whose `grove/` submodule this engine is (`<pack>/grove/grove.py` finds `<pack>/pack.json`). A checkout with the pack's files beside `grove.py`, the layout before the engine had a repo of its own, finds itself, and works as it always did;
4. else the folder `grove.py` runs from. With no `repos.json` there either, every command refuses and says how to name a pack.

`<dev>` is the folder holding the pack's repo (`GROVE_DEV_ROOT` overrides it, as the tests do; a pack outside that layout uses `~/dev`). A pack that is a checkout of `<dev>/<repo>/` (its base clone or a worktree beside it) is named by its repo, and this machine's `config.json` and `repos.local.json` live once in that repo's base clone; a pack anywhere else keeps them in its own folder. `grove info` shows the pack (`pack`, `pack_path`: the folder holding `config.json`). A setting that names no folder, or a `pack.json` grove cannot read, stops every command with the reason rather than falling back quietly.

### `pack.json`

At the pack's root. Every key is optional; the engine's built-in default, used without it, names no team. [examples/pack/README.md](examples/pack/README.md) documents each with a starting value.

| Key | Example | Built in | What it does |
|---|---|---|---|
| `repo` | `"team-pack"` | the repo the pack is a checkout of | The pack's repo under `<dev>`: whose base clone holds `config.json` and `repos.local.json`, and where `--share` opens its `repos.json` PR (`quick-AddRepo-<name>`, `quick-Policy-<name>`). |
| `jira` | `site` `"jira.example.com"`, `cloudId` `"<uuid>"`, `mcp` `"mcp__jira__"`, `statuses` review `"Code Review"` | no site (grove never calls Jira and shows a key without a link), no cloudId, no MCP named (the skills use whichever Jira MCP the session has), statuses `In Progress`, `In Review`, `Done`, `Declined` | The pack's Jira. `site`: the REST calls and ticket links (`JIRA_SITE` still wins). `cloudId` and `mcp` (the MCP server's tool prefix): what the skills and briefs reach Jira through. `statuses`: the project's status for each role a ticket passes through: `start` (work begun: `new-ticket`, a step), `review` (its PR is open: `/finish-ticket`), `done` (merged: `remove`, `done`, `epic --merge`) and `declined` (with done, a step that is finished). The skills and the briefs grove writes name a status by its role and read the names with `grove policy` / `grove info --json`, so they carry no Jira of their own. |
| `githubOrg` | `"acme"` | none: `add-repo` asks for the URL | The owner of a new repo's default URL, `https://github.com/<org>/<name>.git`, and the GitHub Issues tracker `grove tui` offers it. |
| `defaultPolicy` | `{"tracker": "jira:PROJ", "defaultChange": "ticket"}` | no tracker (so quick changes); a repo whose entry names a tracker gets tickets | The policy of a repo whose entry leaves `tracker` or `defaultChange` out, and `add-repo`'s defaults. `tracker` is `jira:<PROJECT>` or `none`. |
| `newTicketQuestions` | Billing work? (`PROJ-900`, an epic) | none | Questions `grove tui` asks about a new ticket before handing it to the launcher: each `{"ask", "trackers" (default all), "instruction" (what the launcher's claude is told, in its create step), "options": [{"value", "label", "detail", "brief" (the brief's line for that answer), "confirm" (a note in the confirmation)}]}`. |
| `logo` | `"logo.py"` | grove's name in plain text | A Python file in the pack with `PIXELS`, `CODES`, `PALETTE` and `LINE`, `grove tui`'s header. |
| `plugins` | `[{"id": "lichen", "name": "Lichen", "command": ["grove-lichen"], "contract": 1}]` | none | Plugins a client (Grove Mobile's bridge) may run for this grove; grove only publishes them ([Plugins](#plugins)). |

### Plugins

A plugin is a program beside grove that adds to what a client shows for it: badges and links on a worktree's row, a panel, actions. The pack declares it in `pack.json`; **grove itself never runs one**, it only publishes the declaration, and a client (Grove Mobile's bridge) runs it.
- **Declared**: `"plugins": [{"id": "lichen", "name": "Lichen", "command": ["grove-lichen"], "contract": 1}]`. `id` is lowercase letters, digits, `-` and `_`, unique in the list; `name` is shown to people; `command` is the program and any arguments, a list run without a shell; `contract` the grove plugin contract it speaks. A declaration that is not one of these is refused naming `pack.json` and the entry (`"plugins"[0]: "command" ...`): `grove info` shows the reason on its `plugins` line, and `--json` lists no plugins.
- **Published**: `grove info` has a `plugins` line (each id, with why one is unavailable), and `grove info --json` has `features.plugins`, a list of `{"id", "name", "command", "contract", "available", "why"}`: `available` is whether `command[0]` is on `PATH` here and its contract is one this grove knows, `why` says what is missing. `contracts` has `"plugins": 1`, so a client can tell a grove with plugin discovery from one without. A grove whose pack declares none publishes `[]`.
- **Implemented by the plugin** (contract 1): `<command> grove-plugin info --json` (`{"id", "name", "contract": 1, "version"}`), `status --json` (badges and links per `<repo>/<folder>` row, a panel, the actions it offers) and `action <id> --json [--row <repo>/<folder>] [--arg name=value]...` (`{"ok": true, "message", "url"}`), each JSON on stdout and exit 0, or exit non-zero with `{"error", "message"}`; under 5 seconds, never printing secrets. The client runs only actions the latest `status` declared, with their arguments checked against it.

### How a pack uses the engine

- **A submodule.** The pack holds this repo as `grove/`, pinned to one commit: `git submodule add https://github.com/<owner>/grove.git grove`. The dependency is visible in the tree and in `git log`, and there is no release step: bumping the engine is a one-line PR in the pack that moves the pin (`git -C grove checkout <commit>`, commit `grove`).
- **The install** is `uv tool install --editable <dev>/<pack repo>/main/grove`: the `grove` command runs the `grove.py` the pack's base clone has checked out, and reads the pack around it.
- **`grove setup install`** lays down the managed files (the engine's, with the pack's conventions put in), sets the global git config, `submodule.recurse true` among it, so `git pull` in the pack's base clone also moves `grove/` to the commit it pins, and clones the repos this machine works with.
- **Worktrees.** Any repo with a `.gitmodules`, the pack's own included, gets `git submodule update --init --recursive` as part of worktree setup (`new-ticket`, `new-quick`, `new-review`, `deps`), since `git worktree add` leaves submodules empty.
- **`grove setup status`** reports a pack whose submodule is not as it pins it: **moved** (the checkout is another commit: `git submodule update --init` there), **not initialised**, **dirty** or **unpushed** (an edit made inside the pack's `grove/`: engine changes are PRs to this repo, from a [worktree of it](#working-on-the-engine), never edits in a pack's `grove/` folder; `grove setup capture` refuses to write there).

### Start your own pack

[examples/pack/](examples/pack/) is a pack to copy, with every `pack.json` key commented in its README:

1. Make a repo for the pack from `examples/pack/`, and clone it as `<dev>/<pack repo>/main`.
2. Add this repo as its `grove/` submodule (`git submodule add <engine URL> grove`), commit and push.
3. Install: `uv tool install --editable <dev>/<pack repo>/main/grove`.
4. Fill in `pack.json`, `repos.example.json` and `dev/conventions.md`; then `grove setup install`.

Anyone installing a pack needs read access to this repo while it is private.

## What is in this repo

| Path | Installed to | Purpose |
|---|---|---|
| `grove.py` | the `grove` command, an editable install of the pack's `grove/` | Every command, for every environment. `grove --help` lists them; the [Command reference](#command-reference) has each one's arguments and flags. |
| `grove_tui.py` | with `grove.py`, by the same install | `grove tui`, the live board ([below](#grove-tui)), built with [Textual](https://textual.textualize.io/); imported by that command only. |
| `pyproject.toml` | read by `uv tool install` | Makes `grove.py` an installable package: the `grove` command and its dependencies, psutil, colorama and textual (`grove tui` only). |
| `dev/CLAUDE.md` | `<dev>/CLAUDE.md` in each environment | The launcher contract, read by every Claude Code session under `<dev>`: the layout, what the user can ask for and what happens, the rules, the two environments, the GitHub Issues conventions; the pack's `dev/conventions.md` goes in at its include line. It has no command syntax: the commands are in the [Command reference](#command-reference) and the skills. |
| `desk/CLAUDE.md` | `<desk>/CLAUDE.md` in each environment, beside `<dev>` | The desk: what a Claude Code session in that folder is for (the user's queue, research, writing, notes in `notes/`) and what it leaves to the launcher (anything that changes a repo). |
| `dev/.gitignore_global` | `<dev>/.gitignore_global` | Global git excludes: virtualenvs, caches, editor folders, and backup copies of secret config files. Wired in through `core.excludesFile`. |
| `claude/skills/start-ticket/` | `~/.claude/skills/start-ticket/SKILL.md` | `/start-ticket`: wraps `grove new-ticket` / `new-quick` and moves a Jira ticket through the Jira MCP, so no API token is needed (a GitHub issue needs only `gh`). Like every skill here it names no Jira: it reads the site, cloudId, MCP and status names from `grove policy`, and says a status by its role (the start, review, done or declined status). |
| `claude/skills/finish-ticket/` | `~/.claude/skills/finish-ticket/SKILL.md` | `/finish-ticket`: rebase on main (or the `--base` branch grove recorded), push, open the PR against it, move a Jira ticket to the review status (or `Closes #12` in the body for a GitHub issue). A quick change skips the PR only in a repo with `directPush` that is not `protected`. |
| `claude/skills/remove/` | `~/.claude/skills/remove/SKILL.md` | `/remove`: wraps `grove remove`, for a change's worktree after its PR merges or a review checkout when the review is done. `remove-ticket/` and `remove-review/` are short skills by its older names that hand over to it. |
| `claude/skills/epic/` | `~/.claude/skills/epic/SKILL.md` | `/epic`, for the epic tab (an integration branch's own tab): show the plan, add, start, merge or mark done a step, mirror the plan in the integration PR, finish the epic. |
| `claude/skills/start-review/`, `review-pr/` | `~/.claude/skills/<name>/SKILL.md` | Reviewing someone else's PR: `/start-review` wraps `grove new-review` (a read-only checkout at `<repo>/review-PR<N>`), `/review-pr` is the review playbook run in it (verify by running code, tests, a GREEN LIGHT or CHANGES NEEDED verdict, a paste-ready comment; nothing posted). |
| `windows/devdrive.ps1` | run by hand, elevated, once per Windows machine | Optional. Puts `C:\dev` on a Windows Dev Drive with every path unchanged ([A Dev Drive for <dev>](#a-dev-drive-for-dev-windows-optional)). |
| `wsl/sshd-herdr.conf` | by hand, with sudo: `/etc/ssh/sshd_config.d/10-herdr-wsl.conf` (WSL) | Optional. The sshd settings that let the Windows herdr reach WSL as a saved machine ([WSL in the Windows herdr](#wsl-in-the-windows-herdr)). |
| `examples/pack/` | not installed | A pack to start your own from ([Start your own pack](#start-your-own-pack)). |
| `tests/` | not installed | The test suite, run against the fixture pack in `tests/pack/` ([Tests](#tests)). |
| `docs/WORKFLOW.md` | not installed | The ticket lifecycle end to end, plus troubleshooting. |

`grove setup install` copies the managed files into place, clones any repo this machine works with (every repo in `repos.local.json` and `repos.json`, or the ones `config.json` names) that has no base clone yet, and sets these global git config values, which the workflow depends on:

| Key | Value | Why |
|---|---|---|
| `init.defaultBranch` | `main` | Base clones and the merge checks assume `main`. |
| `core.excludesFile` | `<dev>/.gitignore_global` | Activates the global ignore file. |
| `core.autocrlf` | `true` on Windows, `input` elsewhere | Line endings: LF in git, CRLF in a Windows checkout, LF in a Linux or macOS one. The one OS-dependent value (below). |
| `core.longpaths` | `true` | Worktree paths plus deep project trees exceed Windows' 260 characters. Git elsewhere ignores it. |
| `pull.ff` | `only` | A base clone must never grow a merge commit of its own. |
| `fetch.prune` | `true` | Deleted remote branches disappear locally, keeping the merge check honest. |
| `push.autoSetupRemote` | `true` | First push of a ticket branch sets upstream without extra flags. |
| `submodule.recurse` | `true` | `git pull` (and checkout, switch) also moves a repo's submodules to the commits it pins: pulling the pack's base clone updates the engine in its `grove/`. |

`core.autocrlf` depends on the OS on purpose: no single value is safe on both. `true` gives a Linux checkout CRLF files, which breaks its shell scripts. On Windows, `false` would commit CRLF and show every touched file as rewritten, and `input` would turn every existing checkout's working files to LF as git rewrites them, in each repo that has no `.gitattributes`. Once every repo carries a `.gitattributes` with `* text=auto`, the setting can go. `user.name` and `user.email` are personal and are not set; `setup` warns if they are missing.

### Agents: Claude Code, OpenCode, Antigravity

grove starts Claude Code by default. It can also start OpenCode (`opencode`) or the Antigravity CLI (`agy`), each a herdr agent kind (`herdr agent start --kind`), so herdr reports its state as it does a claude's and `grove board`, `grove tui` and `grove remove` treat it the same.
- **Which ones a grove offers**: `pack.json`'s `"agents"`, a list of kinds, the default first (`"agents": ["claude", "opencode"]`). Without it, every kind grove knows: `claude`, `opencode`, `agy`, Claude Code the default. A kind grove does not know, or a list that is not one, is refused when an agent is started, naming the setting.
- **Which one starts**: `--agent <kind>` on `new-ticket`, `new-quick`, `new-review`, `open` and `epic --start`; else the kind grove started in that worktree before (recorded in its own git folder, `.git/worktrees/<name>/grove-agent`, so `grove open` brings back the same agent and the record goes with the worktree); else `config.json`'s `"agent"`; else the pack's first. An `--agent` the grove does not offer is refused before anything is made.
- **The model**: `--model` is in the agent's own terms; `config.json`'s `"model"` is for the default agent only, so an `--agent` that is not the default starts on its own default unless `--model` names one.
- `grove info` (and `"features"."agents"` in `--json`) lists the offered kinds, the default and whether each is installed; each row of `grove board --json` has `"agents"`, the kinds running in that worktree (`["opencode"]`), and the TUI's MODEL column shows that kind for an agent whose model grove does not read.

#### OpenCode

- **The start message**: `opencode --prompt <message>`. OpenCode has no folder trust prompt, so nothing is pre-trusted; its first-run "Getting started" panel does not block input.
- **The model**: OpenCode's TUI takes no `--model`. With a model (`--model`, or `config.json`'s `"model"` when OpenCode is the default agent), grove opens the workspace with `OPENCODE_CONFIG_CONTENT={"model": "<it>"}` and starts `opencode --standalone`, a private server that reads it (the shared background service has its own config and would ignore it). Without one, plain `opencode` on the background service and OpenCode's own default. A model is `provider/model`, as `opencode models` lists them (`opencode/big-pickle`).
- **Switching**: OpenCode picks a model in its own picker, not by name, so `grove model <model>` on an OpenCode pane is refused, saying to pick it there (`/models`) or to close the workspace and `grove open --model`. `grove model` lists an OpenCode pane with `-` for its model.
- **Skills and `CLAUDE.md`**: OpenCode reads Claude Code's skills (`~/.claude/skills`) and `CLAUDE.md` files itself, so `grove setup install` writes nothing for it.
- A closed session comes back with `opencode --continue`; `grove remove --close-holders` may stop an `opencode` process.

#### Antigravity (agy)

`"agent": "agy"` in `config.json` (or `--agent agy`) starts the Antigravity CLI. agy gets what claude gets:
- **Folder trust**: each new worktree is added to agy's `trustedWorkspaces` (`~/.gemini/antigravity-cli/settings.json`) before agy starts there, as it is pre-trusted in `~/.claude.json` for claude.
- **The start message** grove hands a new agent: `agy -i <message>`.
- **The model**: `config.json`'s `"model"` is for the agent `"agent"` names, so with agy it is an agy model id (`agy models` lists them, such as `gemini-4-neon-high`), passed as `agy --model`; without one, agy's own default. `grove model` and the TUI's MODEL column read Claude Code transcripts only, so an agy pane shows `?`.
- **The skills and `CLAUDE.md`**: where agy is installed (or `"agent"` is `agy`), `grove setup install` adds an entry to agy's global `~/.gemini/config/skills.json` listing grove's skills where it installs them for Claude Code (`~/.claude/skills`, no second copy), and writes `~/.gemini/config/rules/grove.md`, an always-on rule that includes `<dev>/CLAUDE.md` and `<desk>/CLAUDE.md` (agy reads `GEMINI.md` and `AGENTS.md` only from the working folder up to the repo root, so it would never find them), each for sessions under its folder, and tells agy to read a repo's own `CLAUDE.md` where the repo has no `AGENTS.md`. The rule is generated: install rewrites it. `grove setup status` shows both.

## Setting up a new machine

The same steps on every OS: install [uv](https://docs.astral.sh/uv/), clone the pack's repo as `<dev>/<pack repo>/main` with its submodule, install the `grove` command from the engine inside it, then run `grove setup install`. `<dev>` is the folder you clone the pack into: `grove` takes the folder that holds the pack's base clone as its dev folder, so nothing records it (`C:\dev` on Windows and `~/dev` elsewhere, typically).

The install is **editable** on purpose. `uv tool install` gives `grove` its own virtualenv with psutil, colorama and textual and puts the command on PATH (`~/.local/bin`, on Windows `%USERPROFILE%\.local\bin`; `uv tool update-shell` adds that folder if uv says it is missing). Editable, that command runs `grove.py` straight from the pack's `grove/`: pulling the pack's main (with `submodule.recurse`) updates it with no reinstall, and it reads the pack around it. A plain install would freeze a copy of `grove.py` in uv's tool folder, away from any pack, and need a reinstall after every pull. Reinstall only when `pyproject.toml` changes (a new dependency or command): `uv tool install --editable --reinstall <dev>/<pack repo>/main/grove`. pipx or pip work too (`pipx install --editable ...`).

Prerequisites on Windows: Windows 10 or 11, Git for Windows, the GitHub CLI (`gh`) logged in with access to the pack's and the engine's repos, and Claude Code. uv brings a Python if the machine has none. Node is only needed for the repos that use it.

```powershell
gh auth login
gh auth setup-git
git config --global user.name  "Your Name"
git config --global user.email "you@example.com"
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # uv; then open a new window
git clone --recurse-submodules https://github.com/<org>/<pack repo>.git C:\dev\<pack repo>\main
uv tool install --editable C:\dev\<pack repo>\main\grove
grove setup install
```

`install` first writes `repos.local.json` in the pack's base clone from `repos.example.json` if there is none: this environment's list of repos, each with its URL and policy, yours to edit (`grove policy <repo> --set ...`, or by hand) and never committed. Then it clones every repo there into `<dev>/<repo>/main`. To work with only some of them on this machine, create `config.json` beside it naming them, `{"repos": ["work-app", "<pack repo>"]}`, before running `install`, or afterwards and run `install` again; it only clones what is missing. `config.json` is local and never committed; without a `"repos"` list a machine works with every repo it knows. A repo of your own goes in `repos.local.json` too (`grove add-repo` writes it; see [Shared and local repos](docs/WORKFLOW.md#shared-and-local-repos)).

Each repo's own README or AGENTS.md covers its local environment (its venv, `config.json`, `.env`). Do that setup once in the base clone; `grove new-ticket` builds each worktree its own `.venv` with uv (from `uv.lock`, or from `requirements.txt` with the Python of main's venv), which takes seconds and little disk as uv hardlinks from its cache, copies main's `.env`, and copies any other file your worktree setup names (below).

Optional: set the user environment variables `JIRA_EMAIL` and `JIRA_API_TOKEN` if you want `grove board` and `grove tui` to show ticket statuses and `grove new-ticket` and `grove remove` to move tickets from a plain shell. On Windows, set them once (`setx`, or the Environment Variables dialog) and no restart is needed: grove reads them from the user environment at each use, ahead of the copy a process inherited when it started. The Claude Code skills use the Jira MCP instead and do not need them.

### Worktree setup

What a new worktree gets beyond git's checkout comes from three layers, each overriding the one before key by key, as `repos.local.json` overrides `repos.json`. The repos never learn grove exists, and grove's code names no repo.

1. **Built in**, generic only: the repo's submodules (`git submodule update --init`, when it has a `.gitmodules`), a `.venv` by uv for a Python project, `npm ci` for a Node one with a `package-lock.json` (`npm install` without one), so the lockfile is never rewritten, and main's `.env` copied when it has one.
2. **A profile**, `profiles/<name>.json` in the pack, committed so others can use it, chosen with `"profile": "<name>"` in `config.json`. Named profiles only.
3. **`config.json`'s `"worktree"` section**: this machine's additions, and anything private.

Layers 2 and 3 hold the same shape, settings per repo:

```json
{
  "profile": "team",
  "worktree": {
    "work-app": { "copy": ["common/constants_dev.py"], "run": ["npm run build"] }
  }
}
```

| Setting | Values | Built in |
|---|---|---|
| `copy` | single small files (up to 256 KB) to copy from main, by path inside the repo, when the worktree lacks them. Never a folder, a pattern, anything under `data/`, `out/`, a venv, `node_modules` or a cache, and never `*.local.json`: those are refused ("Data lives once"). A later layer's list replaces the one before, so list `.env` again to keep it. | `[".env"]` |
| `python` | `auto` (`uv sync` with `uv.lock`, else `requirements.txt`), `uv-sync`, `requirements`, `none` | `auto` |
| `node` | `auto` (`npm ci` with `package-lock.json`, else `npm install`), `install` (always `npm install`, which may rewrite the lockfile), `ci` (`npm ci`; `npm install` without a lockfile), `none` | `auto` |
| `run` | commands run in the worktree after the rest, in order, through the shell (cmd.exe on Windows, sh elsewhere); a failing one stops the rest with a warning, and the worktree stays | none |
| `runInReview` | `true` runs `run` in a review checkout too. Without it a review checkout skips them: they would run someone else's PR code. Its copies and installs still happen. | `false` |

A step that fails (git, uv, npm, a `run` command) leaves the worktree, never a half-built `.venv`, and is repeated at the end; [`grove deps`](#grove-deps) finishes it. Starting the app, and other jobs done in a checkout rather than when it is made, are [tasks](#grove-task).

Only paths and commands, never secrets: a secret stays in main and is copied, or read from there. A wrong key, value or path is refused before the worktree is made. `grove policy` shows each repo's resolved setup and the layer each value came from. When grove creates a worktree it also lists the small gitignored files main has that the worktree lacks (not venvs, `node_modules`, `data/`, `out/`, caches, logs or backups) and says where to add them to `copy`.

### A Dev Drive for `<dev>` (Windows, optional)

A [Dev Drive](https://learn.microsoft.com/windows/dev-drive/) is a ReFS volume that Defender scans in performance mode: file-heavy work (a checkout, `uv sync`, `npm ci`, a build) runs faster. `windows/devdrive.ps1` makes one and puts `C:\dev` on it **with every path unchanged**: it shrinks C: (by 200 GB, `-SizeGB` to change), formats the new partition as a Dev Drive and mounts it at the folder `C:\dev`, with no drive letter, so worktrees (their `.git` files hold absolute paths), grove, herdr, Claude Code's per-folder memory and scheduled tasks need no change. It renames the old folder to `C:\dev.old`, copies it onto the drive (robocopy, without junctions, which it lists first), checks every repo with git, and points `UV_CACHE_DIR` and `npm_config_cache` at `C:\dev\.cache` (uv hard-links from its cache only within one drive). `C:\dev.old` stays until you delete it.

Measured on one machine (28 GB, 289,000 files): the copy took 37 s; a 3,300-file checkout ran about 1.5x faster than on NTFS. Small commands (`git status`, `grove board`) stay about the same: their cost is starting `git.exe` and `python.exe`, which stay on C:.

1. Close everything that runs in `C:\dev`. Closing herdr's window is not enough: its server keeps every workspace's agents and shells running. `herdr server stop` ends them (`claude --continue` in a folder resumes its last session afterwards).
2. In **Windows PowerShell, Run as administrator**, outside `C:\dev` (`cd C:\`): `powershell -ExecutionPolicy Bypass -File <path to>\windows\devdrive.ps1 -Check`. It lists what still holds `C:\dev` (`grove holders`), how far C: can shrink and the junctions it will not copy, and changes nothing. Stop what is left and check again until it says Ready.
3. The same without `-Check`: it asks once, then does it. Enabled scheduled tasks that use `C:\dev` are paused during the copy and resumed after.
4. Open a new terminal (for the cache variables), start herdr, check `grove board`; once happy, `Remove-Item -Recurse -Force C:\dev.old`.

The script refuses on a machine whose `C:\dev` is already a mounted volume.

### Setting up WSL

Prerequisites: WSL 2 with Ubuntu, and Claude Code installed inside it (`claude` in WSL, not the Windows one). git and python3 come with Ubuntu. Everything below runs in the WSL shell; nothing comes from Windows. A Mac or another Linux machine is set up the same way under `~/dev`.

```bash
sudo apt install gh
gh auth login                     # its own login; does not borrow Windows' gh
gh auth setup-git
git config --global user.name  "Your Name"
git config --global user.email "you@example.com"
curl -LsSf https://astral.sh/uv/install.sh | sh && . ~/.local/bin/env   # uv
git clone --recurse-submodules https://github.com/<org>/<pack repo>.git ~/dev/<pack repo>/main
echo '{"repos": ["services", "<pack repo>"]}' > ~/dev/<pack repo>/main/config.json
uv tool install --editable ~/dev/<pack repo>/main/grove
grove setup install
```

`config.json` picks this environment's repos, as on Windows; give Windows its own without the repos that live in WSL. Open a new shell afterwards if `grove` is not found. The WSL Claude Code has its own `~/.claude`, so `install` puts the skills there too; its memory is not shared with Windows. A repo already cloned somewhere else in WSL can be moved into place rather than cloned again: `mv ~/services ~/dev/services/main` (check nothing has it open first, and `git worktree repair` there if it had worktrees).

### WSL in the Windows herdr

Optional, for [herdr](https://herdr.dev) users. The Windows herdr can add WSL as a saved SSH machine: WSL's workspaces and agents then show in the same herdr window, under their own heading in the sidebar, and `grove` run in a pane there gets the full herdr integration (`new-ticket` / `new-quick` open a workspace, `remove` closes it; see [Inside herdr](docs/WORKFLOW.md#inside-herdr)). WSL runs its own herdr server, so its panes and agents run in WSL, as in a WSL terminal. It needs herdr 0.9.3 or later on Windows and an SSH server in WSL that only this machine can reach. `grove setup` does none of it.

In WSL, write the sshd settings first so sshd never listens on the default `0.0.0.0:22`, then install it. Ubuntu starts it on demand through `ssh.socket`, which reads the port and address from the settings:

```bash
sudo mkdir -p /etc/ssh/sshd_config.d
sudo install -m 644 ~/dev/<pack repo>/main/grove/wsl/sshd-herdr.conf /etc/ssh/sshd_config.d/10-herdr-wsl.conf
sudo apt-get update && sudo apt-get install -y openssh-server
sudo sshd -t && sudo systemctl daemon-reload && sudo systemctl restart ssh.socket
ss -ltn | grep -E ':(22|2222) '        # must show 127.0.0.1:2222 and nothing on :22
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub   # the host key Windows should see
```

This needs `systemd=true` under `[boot]` in `/etc/wsl.conf` (`wsl --shutdown` from Windows after changing it).

On Windows, in Windows PowerShell (in PowerShell 7 write `-N ''`): a key with no passphrase, since herdr reconnects in the background and cannot ask for one (a passphrase would protect nothing here: this Windows account can already run `wsl -u root`):

```powershell
ssh-keygen -t ed25519 -f "$HOME\.ssh\wsl_herdr" -N '""' -C "herdr-wsl@$env:COMPUTERNAME"
```

Back in WSL, authorize it (replace `<you>` with the Windows user folder name; a one-off read from `/mnt/c`):

```bash
mkdir -p -m 700 ~/.ssh
tr -d '\r' < "/mnt/c/Users/<you>/.ssh/wsl_herdr.pub" >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

Add the host to the Windows `~\.ssh\config` (`User` is the WSL user name):

```
Host wsl
    HostName 127.0.0.1
    Port 2222
    User <wsl-user>
    IdentityFile ~/.ssh/wsl_herdr
    IdentitiesOnly yes
    HostKeyAlias wsl
```

`HostKeyAlias` keeps the WSL host key apart from anything else on `127.0.0.1`. Then in PowerShell:

```powershell
ssh wsl true                          # first time: check the ED25519 fingerprint against ssh-keygen -lf above, answer yes
herdr machine add wsl --label WSL     # interactive: approve installing herdr into WSL's ~/.local/bin
```

WSL appears in the herdr sidebar. Last, in WSL, `herdr integration install claude`, so WSL agents report their state (`blocked`, `working`, ...) to the sidebar and to `grove board`.

WSL shuts a distro down about 15 seconds after its last `wsl.exe` session closes, and with it the WSL herdr server and every agent running there; herdr's SSH connection does not count as a session. Turn that off in `%USERPROFILE%\.wslconfig` on Windows (then `wsl --shutdown` once):

```ini
[general]
instanceIdleTimeout=-1
```

herdr cannot start WSL, so a scheduled task starts it at logon. `conhost --headless` keeps a console window from flashing up; in PowerShell:

```powershell
$me = "$env:USERDOMAIN\$env:USERNAME"
Register-ScheduledTask -TaskPath "\grove\" -TaskName "start-wsl" `
  -Description "Start WSL at logon for the Windows herdr (grove README)." `
  -Action (New-ScheduledTaskAction -Execute "$env:WINDIR\System32\conhost.exe" -Argument "--headless $env:WINDIR\System32\wsl.exe -d Ubuntu --exec true") `
  -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $me) `
  -Principal (New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited) `
  -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5))
Start-ScheduledTask -TaskPath "\grove\" -TaskName "start-wsl"   # try it now: wsl -l -v shows Running
```

Once WSL is up, the Windows herdr starts the WSL herdr server itself when it reconnects, and that server restores its workspaces as fresh shells. Open a workspace on the WSL machine in `~/dev` (the WSL launcher) and run WSL's `grove` and `claude` there. Commands in a pane always talk to the herdr server that owns the pane, so a WSL ticket is started and removed from a WSL pane, and a Windows one from a Windows pane.

## Day to day

| I want to | In Claude Code | In a shell (`grove`) |
|---|---|---|
| Start a ticket | `/start-ticket work-app PROJ-123 ExportOrders` | `grove new-ticket work-app PROJ-123 ExportOrders` |
| Start a feature on an integration branch (a run of PRs that merge into one branch, which alone merges to main) | `/start-ticket work-app PROJ-124 ReadOrders --base PROJ-120-OrderPipeline` | `grove new-ticket work-app PROJ-124 ReadOrders --base PROJ-120-OrderPipeline`: cut from that branch, recorded as `branch.<name>.grove-base`, so `/finish-ticket` rebases on it and opens the PR against it, `grove remove` accepts the worktree once that PR merges, and `grove tickets` / `board` show it |
| Run a big task: a Jira epic or a GitHub epic issue whose steps merge into one integration branch | `/epic` in the integration branch's tab (the **epic tab**) | `grove new-ticket work-app PROJ-201 BillingModule --epic PROJ-200` for the branch ticket; `grove epic PROJ-200` shows the plan; `--start`, `--add`, `--merge`, `--done`, `--sync-pr` ([`grove epic`](#grove-epic)); in `grove tui`, `e` opens the plan live |
| See what is open, and start, open, finish or remove work from one screen | | `grove tickets`; `grove board` adds herdr agent state, ticket status (Jira or GitHub issue) and a review checkout's PR state; `grove tui` is the same live, full screen, and its keys start work (`n`), go to it (Enter), finish it (`f`) and remove it (`x`, or every finished one at once: `X`) |
| Keep track of my PRs once they are up for review | | `grove tui`: the header counts your open PRs; `P` lists them; approvals, changes requested, comments, failing checks and merges are toasts; `u` nudges the reviewers of one waiting too long; `c` parks a row in review |
| Check everything is up to date, toggle repos, edit a repo's policy | | `grove ui` (or `p` in `grove tui`): the repos screen. `grove policy <repo> --set key=value` (this environment), `--share` (everyone, by PR), `--reset`, `--here on\|off` do the same from a shell |
| Start a no-code ticket (configuration, investigation, admin; repos with a `ticketsFolder`) | `/start-ticket workspace PROJ-130 LimitAppToUsers no-code` | `grove new-ticket workspace PROJ-130 LimitAppToUsers --no-code`; in `grove tui`, `n` asks code or no-code |
| Ship a ticket | `/finish-ticket` from inside the worktree | `git push`, `gh pr create`; `grove publish workspace PROJ-130` for a no-code ticket |
| Clean up after merge | `/remove` in the worktree's own tab, or `/remove work-app PROJ-123` from the launcher | `grove remove` in the worktree, or `grove remove work-app PROJ-123` from another folder (`--close-holders` if a tab is still open there) |
| Start the app in a worktree | ask, in the worktree's tab: "fire up the app" | `grove serve` in the worktree (Ctrl+C or `grove stop` stops it), or `v` on its row in `grove tui` |
| Finish a worktree whose setup failed (an empty `.venv`) | ask, in the worktree's tab | `grove deps` in the worktree |
| Set what model a claude runs | `/model fable` in that tab | `m` on its row in `grove tui`, or `grove model fable work-app PROJ-123`; `grove model --default opus` for every claude grove starts |
| Make a micro change with no ticket | `/start-ticket services quick FixReportTypo`, then `/finish-ticket` | `grove new-quick services FixReportTypo` |
| Skip the PR for a quick change (repos with `directPush`) | ask `/finish-ticket` to push straight to main | `grove publish services quick-FixReportTypo` |
| Review someone else's PR | `/start-review work-app 401` from the launcher, then `/review-pr` in the checkout's tab | `grove new-review work-app 401`; again after the author pushes, to move it to the new head |
| Clean up after a review | `/remove` in the checkout's own tab, or `/remove work-app review-PR401` | `grove remove`, or `grove remove work-app review-PR401` |
| Start working with another repo | | `grove add-repo <repo>`: clones `<dev>/<repo>/main`, writes its entry in `repos.local.json`, lists it in `config.json`. `--share` instead opens a PR adding it to the pack's `repos.json` for everyone |

Both environments have every command. Start-ticket prints the worktree path and stops: open a dedicated Claude Code tab in that folder and do the change's work there (inside herdr, grove opens it).

Keep one launcher tab open in `<dev>`: a terminal there running `claude`, for sorting out tickets and starting, finishing and removing changes. `dev/CLAUDE.md` ("The launcher tab") says what it does and does not do. Keep a second persistent tab, the **desk**, in `<desk>` for what is not a repo change. A session in `<dev>` is always the launcher, and a folder under it would inherit the launcher's CLAUDE.md, so the desk lives beside `<dev>`, not in it.

## Command reference

Every subcommand of `grove`, with its arguments and flags. This is the reference for the skills, for agents and for anyone at a shell; `dev/CLAUDE.md` deliberately has none of it, so the launcher acts on what the user asks instead of handing back command lines. `grove --help` and `grove <command> --help` print the same arguments and flags (`tests/test_reference.py` checks that every subcommand and flag in the parser has its entry here).

`grove` is `grove.py` in the pack's `grove/` submodule, installed with `uv tool install --editable <dev>/<pack repo>/main/grove` into `~/.local/bin` (on Windows `%USERPROFILE%\.local\bin\grove.exe`): the same command in every environment, from any shell. It finds the pack above it and `<dev>` from where the pack's base clone is. Where it is not installed yet, `python <dev>/<pack repo>/main/grove/grove.py <command> ...` (`python3` in WSL) runs the same code. In a worktree of the engine, `GROVE_PACK=<pack> uv run grove <command>` runs that worktree's copy ([Working on the engine](#working-on-the-engine)).

**Inside herdr** (a pane with `HERDR_ENV=1`): `new-ticket`, `new-quick` and `new-review` also open a herdr workspace labelled `<folder> (<repo>)` in the worktree and start claude there, without switching to it (the folder pre-trusted in Claude Code's `.claude.json`, so no trust prompt waits, and claude's first message telling it to start: a ticket's brief, or to read the ticket or issue; a quick change's, to ask what it is for when its name does not say); `remove` closes that workspace, and any other herdr pane in the worktree, instead of stopping processes (an agent still working or blocked, or a pane outside that workspace, needs `--close-holders`); run from inside that workspace, grove closes it once the agent there has finished its turn, then removes the worktree. grove still creates and removes the worktree itself. Outside herdr nothing changes ([details](docs/WORKFLOW.md#inside-herdr)).

**Jira**: the skills move tickets through the Jira MCP (the tool prefix and cloudId `grove policy` prints) and pass `--no-jira`. From a plain shell, `new-ticket` and `remove` move them (to the pack's start and done statuses) when `JIRA_EMAIL` and `JIRA_API_TOKEN` are set as user environment variables (Windows: set once, no restart needed). **GitHub Issues**: grove reads and closes them with `gh` (the login PRs already use), the same from the skills and a plain shell; there is nothing to move to In Progress or review.

### `grove new-ticket`
`grove new-ticket <repo> <ticket> [<shortname>] [--base <branch>] [--epic <epic>] [--no-jira] [--model <model>] [--agent <agent>] [--no-code [--note <text>]] [--from-branch [--note <text>]]`: start a ticket. What `/start-ticket` runs.
- `<ticket>`: `PROJ-123` in a Jira-tracked repo; `GH-12`, `#12` or `12` in a GitHub-tracked one. A key from the wrong tracker is refused, and so is any ticket in a repo with no tracker. A closed GitHub issue, or one `gh` cannot read, is refused.
- `<shortname>`: 2-4 PascalCase words joined with hyphens. For a GitHub issue it may be left out: grove makes one from the issue title and prints it.
- It pulls the base clone, creates `<dev>/<repo>/<ticket>-<shortname>` on that branch (or attaches an existing local branch of that name), and sets it up as the repo's [worktree setup](#worktree-setup) says: by default the worktree's own `.venv`, built by uv (`uv sync` from `uv.lock`, or `uv venv` + `uv pip install -r requirements.txt`, with the repo's pinned Python or else main's venv's), a `.env` copy and `npm ci` (`npm install` without a lockfile); a profile or `config.json` adds files to copy (a gitignored `common/constants_dev.py`, say), changes the installs, or adds `run` commands. It then lists the small gitignored files main has that the worktree lacks. Data and caches stay in main. It refuses a base clone that is not on a clean `main`, a folder that exists already, or a worktree setup with a refused `copy` entry (a folder, data, a cache, a large file).
- `--base <branch>`: cut the worktree from that branch (`origin/<branch>`, or a local branch of that name, such as the integration branch's own worktree) instead of main, and record it as `git config branch.<name>.grove-base`. From then on `/finish-ticket` rebases on it and opens the PR against it, `publish-quick` pushes to it, `remove`'s merge check uses it, and `tickets` and `board` show it. A branch that is neither on origin nor local is refused.
- Without `--base`, a step of an epic is cut from the epic's integration branch: when the repo records one for any epic ([`grove epic`](#grove-epic)), grove reads the ticket's parent in Jira (with `JIRA_EMAIL` / `JIRA_API_TOKEN`, even with `--no-jira`: reading moves nothing; in a GitHub-tracked repo, the recorded epics' steps with `gh`) and, when that parent's integration branch is recorded here, cuts from it as `--base` would, printing `(base <branch>, from epic PROJ-200)`. The branch's own ticket (a child of the epic too) is cut from main. A repo that records no epic is not looked up. Without a token grove says it could not tell and cuts from main (the skill passes `--base` itself); when Jira cannot be read it refuses, naming `--base <branch>` or `--base main`. An explicit `--base`, `main` included, always wins.
- `--epic <epic>`: this ticket's branch is that epic's **integration branch** (start the branch ticket with it): recorded as `git config branch.<name>.grove-epic`, beside `grove-base`, so git drops it with the branch. Refused when the repo already records another branch for that epic, or for a repo whose tracker is neither Jira nor GitHub (`GH-33`, `#33` or `33` for a GitHub-tracked repo's epic).
- `--no-jira`: leave Jira alone; without it, a Jira ticket moves to the start status (In Progress) when `JIRA_EMAIL` and `JIRA_API_TOKEN` are set.
- `--model <model>`: inside herdr, the model the worktree's agent starts on (Claude Code: `claude --model`, `opus`, `sonnet`, `haiku`, `fable`, or a full id; OpenCode: `provider/model`). Without it, `config.json`'s `"model"` ([`grove model`](#grove-model)) when the agent is the default one, and without that the agent's own default.
- `--agent <agent>`: inside herdr, the agent started in the worktree's workspace: `claude`, `opencode` or `agy`, one the pack offers ([Agents](#agents-claude-code-opencode-antigravity)). Without it, `config.json`'s `"agent"`, else the pack's first. Refused, before anything is made, for one the grove does not offer.
- `--no-code`: a **no-code ticket**, whose work is configuration, investigation or admin rather than a code change (checking a domain's DNS records, limiting an Entra app to its users). Only in a repo whose policy has a `ticketsFolder` (`grove policy <repo> --set ticketsFolder=tickets`); any other is refused. The worktree and branch are the usual `<ticket>-<shortname>`, and grove also writes `<ticketsFolder>/<ticket>-<shortname>/README.md`, uncommitted: a link to the ticket, the Confluence page (none yet), status, What, Done when and a dated Log (one the branch has already is kept). It writes a brief to `~/.grove/briefs/<repo>-<folder>.md`: do the work (asking before changing anything outside the repo), keep the Log, record it in the ticket as comments (HTML for Jira, through the Atlassian V2 MCP), keep the topic's Confluence page current by the Confluence conventions (the pack's `dev/conventions.md`), and finish with `/finish-ticket`, which in a `directPush` repo pushes the notes straight to main ([`grove publish`](#grove-publish)). When grove could not move the Jira ticket (no token, `--no-jira`), the brief starts by having its claude move it. Inside herdr, the workspace's claude starts on that brief; outside, grove prints the line to tell it.
- `--note <text>`: with `--no-code`, added to the end of the brief (what `grove tui` passes from its text box); with `--from-branch`, the hand-over note.
- `--from-branch`: continue the change on this machine, from the branch another machine pushed (see [`grove handoff`](#grove-handoff)), instead of cutting a new one. The worktree is `origin/<ticket>-<shortname>` as pushed, tracking it; without a ShortName, origin's one branch for the key gives it. `--base` is then only recorded (the branch is not cut from it). Its claude is briefed (`~/.grove/briefs/<repo>-<folder>.md`) with the hand-over: the branch's commits since its base and their diffstat, read from git here, the `--note` from the other machine, the ticket to read, and not to rewrite what was pushed from there. Refused, with nothing made, when origin has no such branch, or when a local branch of that name has commits origin's lacks (this machine's own work); a local branch behind origin's is moved up to it. Not with `--no-code`.

### `grove new-quick`
`grove new-quick <repo> <shortname> [--base <branch>] [--model <model>] [--agent <agent>] [--from-branch [--note <text>]]`: start a quick change, `<dev>/<repo>/quick-<shortname>` on branch `quick-<shortname>`, with dependencies installed as for a ticket and no tracker step. What `/start-ticket <repo> quick <ShortName>` runs. `--base <branch>`, `--model <model>`, `--agent <agent>` and `--from-branch` (with `--note`, the hand-over note) as for `new-ticket`.

### `grove handoff`
`grove handoff [[<repo>] <folder>] [--note <text>] [--json]`: on the machine a change was worked on, check it can be continued on another machine, and print the command that does it there (`grove new-ticket|new-quick ... --from-branch`, with `--base` when one is recorded, `--agent <kind>` when the agent grove started in the worktree is not the default one, and `--note`; the other machine refuses an `--agent` its pack does not offer, before anything is made). Only the branch travels, through origin, never a process or a folder. It commits, pushes and stops nothing, and refuses whatever would leave work behind: uncommitted or untracked changes, a branch origin lacks, commits not pushed. When origin is ahead (the other machine pushed since) it says so and goes on: nothing here is lost. Grove names no machine; the person, or a program such as grove-mobile, runs the command on the other one. Leave the worktree idle afterwards; once the work goes on there, `grove remove <repo> <folder> --force` removes it here (its commits are on origin).
- `--note <text>`: what is left, put in the command as the hand-over note the claude there is briefed with.
- `--json`: one document on stdout (`handoff` contract 1): `ok`, `repo`, `folder`, `branch`, `base`, `head`, `subject`, `behind`, `note`, `agent` (the agent kind grove last started in the worktree, `null` for none) and `command` (the argv to run there); a refusal is `{"version": 1, "ok": false, "why": ...}` with exit 1.

### `grove publish`
`grove publish <repo> <folder>`: skip the PR. `<folder>` is a quick change's (`quick-<Name>`) or a no-code ticket's (`PROJ-123-Name`, or just its key when one worktree matches). Rebases it on `origin/main` (or its recorded `--base` branch), pushes it straight there, and pulls `main`; the worktree is then removed as usual (`grove remove` sees the branch in main, so merged). Only for repos with `"directPush": true` and not `"protected": true` (`grove policy` shows both); any other repo is refused, a protected one whatever its `directPush` says. A ticket must be a no-code one (its `<ticketsFolder>/<folder>/` exists): a code ticket always goes through a PR. It moves no ticket: `/finish-ticket` moves a no-code ticket as its state says. It refuses uncommitted changes, and pushes nothing when the rebase conflicts.

### `grove publish-quick`
`grove publish-quick <repo> <shortname>`: the same as `grove publish <repo> quick-<shortname>`, by its older name.

### `grove new-review`
`grove new-review <repo> <pr> [--model <model>] [--agent <agent>]`: check out someone else's PR to review it. What `/start-review` runs.
- `<pr>`: `401`, `#401` or `PR401`.
- It reads the PR with `gh` (warning when it is merged or closed), pulls the base clone, fetches `refs/pull/<N>/head` and creates `<dev>/<repo>/review-PR<N>` detached at it, with no local branch. Dependencies as for a ticket, but with `uv sync --frozen`, so the lockfiles stay as the PR has them, and without the worktree setup's `run` commands (someone else's PR code) unless the repo's setup has `"runInReview": true`.
- Run again for the same PR, it moves the checkout to the PR's new head and lists the commits pushed since (or says the PR was rebased).
- `--model <model>` and `--agent <agent>` as for `new-ticket`.

### `grove remove`
`grove remove [[<repo>] <folder>] [--force] [--close-holders] [--no-jira]`: remove a worktree grove made. What `/remove` runs.
- With no arguments, the worktree it runs in; with `<folder>` alone, a folder of the repo it runs in. `<folder>` is `PROJ-123[-Name]`, `GH-12[-Name]`, `quick-<Name>` or `review-PR<N>` (also `PR<N>`), or the whole folder name; a bare number is refused (issue or PR?).
- A ticket's or quick change's worktree must be merged (a merged PR, or an ancestor of `origin/main` or of its `--base` branch) and clean. It goes with its branch, main is pulled, and a Jira ticket moves to Done (with `JIRA_EMAIL` / `JIRA_API_TOKEN` and no `--no-jira`); a GitHub issue is confirmed closed, or closed with `gh` (`Closed by #<PR>, merged.`).
- A review checkout must be clean and needs no merge. It goes with any leftover review branch (`pr<N>`, `pr-<N>`, `review-PR<N>`, or a local branch at the PR's head; never `main`, never one checked out elsewhere); main is not pulled and no tracker moves.
- The worktree's own `.venv` goes with it (an older worktree's `.venv` link to main's venv goes first, by itself, so main's venv is never touched).
- A submodule checked out in it (a pack's `grove/`) goes with it once its own tree is clean too: no uncommitted change and no commit its remote lacks (refused otherwise, as a change that belongs in the submodule's own repo; `--force` discards it). grove checks this itself and passes git's `--force`, which refuses any worktree with a submodule; it never runs `git submodule deinit`, whose registration main and every worktree share.
- **From outside the worktree** it refuses while a process has its working directory inside it (an open agent tab, an orphan `ssh -N`), listing them. **From inside it** (grove's working directory, or that of the shell or agent running it, is there) it checks everything now, does the GitHub issue step, then starts a detached reaper and exits: the reaper waits until nothing holds the folder, checks that `HEAD` has not moved and the worktree is still clean, and removes it. It stops one kind of holder itself, an orphaned, idle ssh tunnel (an `ssh -N` whose parent is gone, the agent that opened it having ended, with nothing connected to its local ports), and logs its pid and local ports, never where it forwards to; anything else it waits for, as it names in its log (`held by ssh tunnel (pid 49072), claude (pid 7)`). A `git` that started moments ago (a status read, grove tui's or grove board's, passing through) it waits out without naming. Until then `tickets` and `board` show "removal pending"; its log is `~/.grove/logs/<repo>-<folder>.log`. Run again from outside, it removes it now and stops a waiting reaper (or finishes after one that died).
- `--force`: remove an unmerged or dirty worktree, discarding the branch or the changes. A GitHub issue is then left open.
- `--close-holders`: stop the processes holding it, children before their shells: only claude, node, the shells (bash, sh, zsh, powershell, pwsh, cmd, conhost) and idle ssh tunnels; anything else is named and refused. Inside herdr, close its panes even while an agent there is working or blocked.
- `--no-jira`: leave Jira alone (the skills move the ticket through MCP).

### `grove remove-ticket`
`grove remove-ticket <repo> <ticket> [--force] [--close-holders] [--no-jira]`: `remove` by its older name. `<ticket>` is `PROJ-123`, `GH-12` or `quick-<ShortName>`.

### `grove remove-quick`
`grove remove-quick <repo> <shortname> [--force] [--close-holders]`: `remove` by its older name, for `quick-<shortname>`.

### `grove remove-review`
`grove remove-review <repo> <pr> [--force] [--close-holders]`: `remove` by its older name, for `review-PR<pr>`.

### `grove add-repo`
`grove add-repo <name> [<url>] [--scope work|personal] [--tracker jira:<PROJECT>|github:<owner>/<name>|none] [--no-tracker] [--default-change ticket|quick] [--direct-push] [--share]`: work with a repo in this environment: clone `<dev>/<name>/main`, keep its entry in `repos.local.json` and list it in `config.json` (when it has a `"repos"` list).
- A new repo gets an entry in `repos.local.json` with the policy the flags give (no PR: it is this developer's own); flags given again change its entry (an old entry in `config.json` moves to `repos.local.json`).
- A repo `repos.json` lists keeps its committed policy (flags are ignored, with a warning: override it with `grove policy <repo> --set`, or change it for everyone with `--share`). Defaults: `--scope work`, and the pack's default policy (`pack.json`'s `defaultPolicy`, such as `--tracker jira:PROJ`, `--default-change ticket`; always `quick` with no tracker). `--no-tracker` is `--tracker none`. `--direct-push` lets a quick change skip the PR.
- `<url>`: the clone URL; default the existing clone's `origin`, else `https://github.com/<githubOrg>/<name>.git` (`pack.json`'s). Without either, give it.
- `--share`: open a PR from `<dev>/<pack repo>/quick-AddRepo-<name>` adding it to `repos.json` for everyone; after it merges, `grove remove <pack repo> quick-AddRepo-<name>`.

### `grove epic`
`grove epic [<epic>] [--link [<branch>]] [--unlink] [--repo <repo>] [--json] [--start <step> [<ShortName>] [--anyway] [--no-jira] [--model <model>] [--agent <agent>]] [--add <summary> [--after <step>] [--why <text>] [--what <text>] [--done-when <text>] [--label <label>]...] [--merge <step> [--anyway]] [--done <step> [--anyway]] [--sync-pr]`: a big task, a Jira epic or a GitHub issue, on one screen. Its children are the plan (in Jira each step a child Task, one identified but not started a Backlog child; on GitHub, the issues of its task list and its sub-issues, [below](#epics-on-github)), one **integration branch** (the branch ticket's) alone merges to main, and each step is its own worktree cut from that branch, its PR going there. What the epic tab's `/epic` skill runs.
- `<epic>`: the epic's key, `PROJ-200`, or `GH-33` (`#33` and `33` too) for an issue of a GitHub-tracked repo. Left out, the epic of the checkout it runs in: the one its branch is the integration branch of, the one its base branch is, or (with a Jira token) its ticket's parent.
- Shown: the epic's summary and status; its integration branch, how far ahead of and behind `origin/main` it is (as last fetched), and its PR (draft until the epic is ready); then each child in the epic's order (Jira's rank) with its status, its worktree here (any repo) and that worktree's agent state (herdr), its PR: its worktree branch's, or for a step whose branch is gone the newest PR into the integration branch from a branch of its key, with `, conflicts` when GitHub says it cannot merge and ` -> <base>` when it goes anywhere else than it should; and WAITS ON, the steps it waits on with their status: its Jira **Blocks** links where it "is blocked by" another child of the epic (a link to an issue outside the epic is not a step's, and is left out). `*` marks the branch ticket. Below: how many steps are done and which are open, a warning for a child's worktree not cut from the integration branch, and `(not a child)` rows for worktrees cut from it that are no child of the epic. One Jira search, one GitHub request for the heads and one `gh pr list --base <branch>`; it reads only. Without `JIRA_EMAIL` / `JIRA_API_TOKEN` it shows what is known here (the branch, its ticket's worktree and the worktrees cut from it) and says the plan is Jira's.
- `--json`: the same plan as JSON (`epic_plan`): the epic, the branch with ahead / behind, the integration PR, each child's status, worktrees with agent state, PR (state, review, mergeable, base) and `waits_on`, the strays, the counts and the warnings. `grove tui`'s epic screen reads the same. The document starts with `grove`, this grove's identity ([`grove info --json`](#grove-info)'s object), the plan's fields following as before.
- `--start <step> [<ShortName>]`: start a step of the epic, from anywhere: `new-ticket` with the integration branch as its base (the epic is known, so Jira's parent is not asked again), the ShortName from the step's summary when not given, the step to In Progress (`--no-jira`: left as it is), and, inside herdr, its workspace opened with claude given a **step brief** (`~/.grove/briefs/<repo>-<folder>.md`: step `<key>` of `<epic>`, its base and where its PR goes, the steps already merged into the branch with their PRs, the epic's description as the rules, read the ticket for the step itself, commit and push as it goes, `/finish-ticket` when done; the epic tab's workspace), the same way a no-code ticket's claude is briefed. Refused, with nothing made: a key that is no child of the epic, the branch ticket itself, a step Done or Declined, and a step that waits on another not Done yet, named (`--anyway` starts those all the same). A step with a worktree already is not started again: grove says so and switches to its workspace. Needs `JIRA_EMAIL` / `JIRA_API_TOKEN` (it reads the children); without them it says to use `new-ticket ... --base <branch>`. `/epic start` and `grove tui`'s epic screen run it.
- `--link [<branch>]`: record `<branch>` as the epic's integration branch, `git config branch.<branch>.grove-epic <epic>`: a worktree's folder, its branch or its ticket key (`PROJ-201`), or a branch on origin or in the base clone; left out, the branch of the checkout it runs in. From then on `new-ticket` cuts the epic's other children from it without `--base`. One branch per epic: another is refused until `--unlink`.
- `--unlink`: forget the epic's integration branch; the branch is untouched. Removing the branch (its worktree, after it merges) drops the link anyway.
- `--repo <repo>`: the repo the integration branch is in. For `--link`, default the checkout it runs in; to show an epic, default whichever repo records it.
- `--add <summary>`: add a step. grove creates the child Task itself, over Jira's REST API (no claude in the loop): type Task, parent the epic, Backlog, assigned to you (`/myself`), the epic's labels (else a sibling's: the `--after` step's, else the newest child carrying any; `--label` adds one and is needed when none carries one), and an ADF description by the conventions: `## Why` (`--why`, default "A step of <epic card>: <its summary>."), `## What` (`--what`, a line per bullet, default the summary), `## Done when` (`--done-when`, a line per bullet, always ending "Merged into <the integration branch>."), and with `--after <step>` a `## Builds on` card; the project's keys in the text become smart-link cards, URLs links. `--after <step>` also makes a Jira **Blocks** link (that step blocks the new one, read back to check it reads that way round, so WAITS ON shows it) and ranks the new step right after it (Jira's agile rank API); without it the step goes last. Refused, with nothing written: a key that is no child for `--after`, no label to give, no token. Prints `<KEY> created: <summary>`. Then the integration PR's Plan (`--sync-pr`) when it has an open one.
- `--merge <step>`: land a step. Its PR into the integration branch merged on GitHub (`gh pr merge --merge`: a merge commit, the step's branch kept), the integration branch pulled (fast-forward only) in its worktree here (or its local branch fetched), the step to Done in Jira, and the integration PR's Plan updated; each stage numbered as it goes, and it ends naming the step's worktree, which `grove remove` can now take. Refused before anything moves: no PR, a PR into another branch or closed, a draft, conflicts, failing checks, changes requested; and, unless `--anyway`, a PR not approved yet or with checks still running. A failed merge stops it there. A PR merged already (by hand on GitHub) gets the rest: pull, Done, Plan.
- `--done <step>`: the step to Done in Jira, nothing else: a step done on the integration branch itself, with no PR of its own. Refused for a step whose PR is open (`--merge` lands it; `--anyway` moves it all the same) and for the branch ticket. Then the Plan.
- `--sync-pr`: write the plan into the integration PR's body as its `## Plan` section, between `<!-- grove:plan ... -->` and `<!-- /grove:plan -->`: the epic as a link and the merge order (each step merges into the branch by its own PR, the branch to main when the epic is ready), a task-list line per step in Jira's order (ticked when Done: key as a link, summary, status, its PR and state, what it still waits on), `N of M steps done`, the branch's own ticket, and follow-ups with a PR. Replaced on every run, the rest of the body untouched (a new section goes before a closing "Generated with Claude Code" line); unchanged, nothing is written. `--add`, `--merge` and `--done` run it after themselves; `/epic finish` runs it last. Refused when there is no open integration PR.
- `--merge` and `--done` refuse a key that is no child of the epic and the branch ticket (it goes Done when the branch merges to main). Each verb takes one at a time, and every one needs `JIRA_EMAIL` / `JIRA_API_TOKEN`; without them `/epic` does the same through the Atlassian MCP.
- <a id="epics-on-github"></a>**Epics on GitHub.** In a repo whose tracker is `github:<owner>/<name>` an epic is a GitHub issue, `GH-33`, and the same verbs work with the same `--json`:
  - *The plan.* The epic's **steps** are other issues of that repo: its **sub-issues** (GitHub's own, in their order) and the issues its body lists as a **task list** (`- [ ] #26 title` or `- [ ] https://github.com/<owner>/<name>/issues/26 title`; an item naming another repo's issue, and a mention outside a task list, are no step), read together: sub-issues first, then the task list's others. The **branch ticket** is the step whose branch is the epic's integration branch (`new-ticket <repo> GH-34 <ShortName> --epic GH-33`, or `grove epic GH-33 --link <branch>`); the integration PR is the PR from that branch. An issue number belongs to its repo, so `GH-33` is looked up in the repo that records it (the one the command runs in first, else `--repo`).
  - *Status.* An issue is **Open**, **Done** (closed as completed) or **Declined** (closed as not planned): the words Jira's plan uses, so `done`, `open`, `--start`'s refusals and the Plan work as they do there. There is no **WAITS ON**: GitHub has no link grove reads, so `waits_on` is `[]` and `--start` has nothing to refuse.
  - *Steps cut from the branch.* `new-ticket <repo> GH-26` without `--base` reads the repo's recorded epics (the epic, its sub-issues, its task list, with `gh`) and, when one lists the ticket, cuts it from that epic's integration branch (`(base <branch>, from epic GH-33)`); the branch's own issue is cut from main; `gh` unreadable refuses, naming `--base <branch>` (`--base main` for none), as an unreadable Jira does. `--start` briefs the step's claude to read its issue and the epic's with `gh issue view`.
  - *Done is closed.* A PR into an integration branch does not close its issue (GitHub closes on merges to the default branch only), so `--merge` merges the PR and then **closes the step's issue** as completed, and `--done` closes it for a step done on the branch itself. `--add` **creates the issue** (`gh issue create`, assigned to you, `--label` as given, a body by the Jira step's shape: `## Why`, `## What`, `## Done when` ending "Merged into <branch>.", `## Builds on` with `--after`'s issue) and **lists it in the epic's task list** right after `--after`'s item (else after the last item; an epic with no task list gets a `## Steps` section), and, when the epic has sub-issues, makes it one of them too (GitHub places it last). `--sync-pr` writes the same `## Plan` into the integration PR, its steps linked to their issues.
  - *`--json`* is the same plan (`epic` contract 1: new fields are no new version): `jira` and `jira_why` mean "the tracker was read" and why not, and `tracker` (`jira` or `github`) and `tracker_repo` (`<owner>/<name>`, `""` for Jira) say which. `grove info --json`'s `features.epics` is available for a GitHub-tracked repo when `gh` is on PATH, with no Jira token. The live example: grove-mobile's #33 is an epic written as a task list with children #26 to #32.
- Not done yet: creating an epic in one go from the launcher (the epic, its branch ticket, the worktree started with `--epic`), grouping the board by epic, rebasing the branch and finishing the epic from the screen.

### `grove tickets`
`grove tickets [<repo>]`: list worktrees, each with its branch, any recorded `--base`, "removal pending", and each review checkout's PR state.

### `grove board`
`grove board [<repo>]`: every open worktree with its herdr workspace and agent state (whenever a herdr server is running, inside herdr or not) and its ticket's status and summary from its tracker: Jira (with `JIRA_EMAIL` / `JIRA_API_TOKEN`) or the GitHub issue's open/closed (with `gh`); for a review checkout, its PR's state (open, draft, approved, changes requested, merged, closed) and title, with `gh`.

`grove board --json [<repo>]` prints the board as one JSON document on stdout, and nothing else there (a warning goes to stderr), for a program such as grove-mobile's bridge: `grove` first, which grove it came from and what that grove can do ([`grove info --json`](#grove-info)'s object, so a client working with several groves keys everything by it), then `version` (1), `at` (epoch seconds), `rows` (the rows `grove tui` shows, from its own `Board.rows`: `id`, `repo`, `folder`, `path`, `branch`, `kind`, `state`, `agent` and `agent_top`, `workspace` (grove's herdr workspace for it, or null), `ticket` and its `status`, `summary`, `pr` as gh lists it with `statusCheckRollup` and `reviewDecision` (a review checkout's: its number and status line), `git` (`ahead`, `behind`, `dirty`, the last commit), `base`, `epic`, `models`, `running` with each task's `urls`, `needs_you`, `pending`), `review_requests` (the PRs asking for your review) and `my_prs` (your own open PRs, as `grove tui`'s P list has them), `default_model`, and what could not be read and why: `herdr` and `jira` (`read`, `why`), `review_requests_why`, `my_prs_why`, `pr_errors` (per repo). With no herdr server, gh unreachable or no Jira token the document is still whole and the exit 0. `--local` reads nothing over the network (no gh, no Jira): worktrees, git and herdr only, `remote_read` false and the network's fields empty, in well under a second on a quiet machine, for a bridge that asks every few seconds: two `git for-each-ref` per repo and one `git status` per worktree, herdr and the running tasks' ports read at the same time. Neither form writes `grove tui`'s records of the review requests and PRs it last saw (`~/.grove/review-requests.json`, `~/.grove/my-prs.json`), so the next `grove tui` still announces what arrived.

### `grove tui`
`grove tui [<repo>]`: the board, live and full screen, for a person at a terminal, and the place to start, open, finish and remove work and set up repos. One row per open worktree, grouped by repo: its state (below), its agent's state, the model its claude runs and herdr workspace, its ticket's status, its PR (number, open / draft / merged / closed, checks passed / failing / pending, approved or changes requested; a review checkout's PR state) and, when it is not main, the base branch it goes to. A pane under it shows the selected worktree in full: ticket and summary with a link, PR with a link (and, once merged, that the worktree can be removed), ahead / behind its base as last fetched, uncommitted files, last commit, herdr workspace, model and path. It reads herdr every 2 seconds, every worktree's git (and its claudes' models) at once every 15 (no fetch: two `git for-each-ref` per repo for its branches' last commit, ahead / behind and upstream, and one `git status` per worktree, without taking the index lock; a detached review checkout is read on its own), and gh and Jira every 60: one GitHub request per repo for just its open worktrees' branches (a repo not on GitHub: `gh pr list`), every repo and the tickets at once, and Jira only with `JIRA_EMAIL` / `JIRA_API_TOKEN` (without them the ticket column says `no token`). Reading never writes, but for its records of the review requests and your PRs it last saw (`~/.grove/review-requests.json`, `~/.grove/my-prs.json`).
- **Review requests**: on the same 60-second clock, one `gh search prs --review-requested=@me` asks GitHub which open PRs, in any repo, ask for your review. The header counts them (`2 to review`), and one that was not there at the last read is a toast: the TUI's own and, inside herdr, a herdr notification (`herdr notification show`), which shows over whatever workspace you are in, so a request lands while you are deep in a ticket's tab. The first read announces nothing: the count says what already waits. `R` lists them, newest activity first, with author and draft; picking one opens it in the browser or, when its repo is cloned here, checks it out to review (`grove new-review`, as `n` would). With gh unable, the header says `review requests not read` and why.
- **Auto review** (`"autoReview": true` in a repo's policy: `grove policy work-app --set autoReview=true`, or `e` on the repos screen): inside herdr, a request in that repo is not only a toast; the TUI checks it out (`grove new-review`, no question asked), opens its workspace with claude without switching you to it, and hands that claude a brief: `/review-pr` as a second look (the author reviewed it before asking, so a little critical, not exhaustive), ending with the verdict and a comment, and a question: post it as an approval, a request for changes or a comment? Nothing is posted until you answer in that tab. A request is new when it was not asking at the TUI's last read, kept across runs in `~/.grove/review-requests.json`, so one that arrived while no TUI ran is started at the next one; turned on, it starts with the requests that arrive from then on (`R` checks out one already waiting). Drafts wait until they are ready. Asked again after you reviewed (the author pushed and re-requested), the checkout moves to the PR's new head and its claude looks at what changed first. Outside herdr nothing is started: there is no claude to hand it to.
- **My PRs**: on the same clock, one GraphQL request (`gh api graphql`, a query) reads every open PR you wrote, in any repo: for each, its branch, when it was opened or last marked ready, the reviewers asked and not yet answered, its review (**none yet**, **commented**, **approved** or **changes requested**, from each reviewer's latest review, GitHub's own decision first; your own reviews and comments and bots' do not count), its checks and its last activity. (`gh search prs --author=@me` has none of reviews, reviewers or checks, hence GraphQL.) The header counts them (`3 waiting on review, 1 approved, 1 changes requested`: waiting is open, not a draft, neither approved nor sent back). `P` lists them, changes requested and failing checks first, then the longest waiting, drafts last, each with its ticket and the ticket's status where its branch names one (Jira with a token, as the board reads it) and its worktree here, if any; a PR with no worktree here still lists. Picking one goes to its worktree (as Enter does) or opens it in the browser. Each read is compared with the last, kept across runs in `~/.grove/my-prs.json` (the same request asks GitHub for the state of the PRs open at the last read, so a merge is told from a close): approved, changes requested, new comments (reviews or not, by others), checks turning failing, merged and closed unmerged are a toast, the TUI's and, inside herdr, a herdr notification (past three at once, one for them all); an approval or a request for changes says how many comments came with it (`Feature (kim) · 1 comment`), and one with something to answer also goes to the PR's claude ([below](#grove-tui): `autoAddress`). A merge also asks, on the board, to move its Jira ticket to **Done** now (the ticket its branch names; several merges in one question; one Done already is left out): `grove done`, or without a Jira token a brief to the launcher's claude. The worktree stays, for `X`, which then finds the ticket Done; declined, `X` moves it as before. So a ticket waits in the review status exactly until its PR merges, worktree here or not.
- **The review nudge**: a PR of yours nobody has reviewed for `reviewNudgeDays` **working days** (`config.json`; 2 without it; `0` or `false` turns it off; Saturdays and Sundays are not counted), counted from when it was opened or marked ready, from the latest review by someone else (a bot or your own do not count), or from your last nudge, is flagged **`waiting Nd`** in `P`, on its board row (parked too) and in the header (`1 waiting too long`), and is a toast once, as it crosses the line (kept in `~/.grove/my-prs.json`, so not again every read, and not on the first). A draft, or a PR approved or sent back, waits on you, not a reviewer, so it is never flagged. `u`, on the row in `P` or on the board, drafts a short reminder for the reviewers asked, by `@login` (`grove nudge`'s text), shown to edit; **Post it** posts it as a PR comment (`grove nudge`: `gh pr comment`, the one write of the author side, and only behind that button) and records when, so the flag says **`nudged Nd ago`** and the clock starts again. A PR with no reviewer requested says so instead of drafting: ask someone first, on GitHub. One notice per transition; the first read ever announces nothing; a PR you opened since is not news. With gh unable, the header says `my PRs not read` and why.
- **Parking** (`c` on a row **in review**): its herdr workspace closes (`grove close`, after a confirmation; only with its claude idle, never one working or waiting at a prompt, as for `f`), the worktree left as it is. The row is then **parked**, dimmed, below the rows in review; Enter (`grove open`) brings the workspace back, and `claude --resume` there picks up its session. Any in-review row with no herdr workspace or pane open in it counts as parked; a parked row's PR still gets its review hand-off (below).
- **A review to answer goes to its claude** (`config.json`'s `autoAddress`): inside herdr, when a review on your PR has something to answer, **changes requested**, **new comments** (a review's or the conversation's), or an **approval with comments** (a review body or inline comments: a nit), the TUI hands it to the claude of the PR's worktree here. Its workspace open, that claude gets the brief as soon as it is idle, never interrupted while it works or waits at a prompt; parked, the workspace reopens first without switching you to it (`grove open --no-focus`). The brief, its own file (`~/.grove/briefs/<repo>-<folder>-PR<n>-review.md`, the worktree's first brief left as it was), says who reviewed, how and where, and asks it to read the review and the inline comments with `gh`, latest first; for changes requested, address each point (or say why not); for an approval or comments, take the optional nits that are cheap and right and say why not for the rest; then run the tests and report. One hand-off per PR per read, the strongest kind (an approval and the comments after it are one); a plain approval with nothing said stays a toast (and a merge offer once it merges), as does a PR with no worktree here or one with neither a workspace nor parked. The values:
  - `true` (the default, as without it): address and report. It drafts a reply per comment, commits if it helps, and pushes nothing, replies to nothing on GitHub and moves no ticket until you say so.
  - `"reply"`: as `true`, and once the tests pass it pushes its commits and replies to each comment on GitHub (an inline one in its thread), saying what changed or why not. Merging, re-requesting review and moving the ticket stay yours; with a test failing or a point that needs your call, it pushes nothing and asks.
  - `false`: no hand-off at all; the toast stays.

  Outside herdr there is only the toast.
- **STATE**, the first that fits: **active** (an agent working or blocked in it, uncommitted or unpushed work, or started lately), **in review** (its PR open, nothing uncommitted or unpushed; **parked** when no herdr workspace or pane is open in it), **stale** (no open PR and nothing changed, commit or uncommitted file, for `staleDays` days: `config.json`'s `"staleDays"`, 7 without it; or its PR closed unmerged), **done** (its PR merged and nothing uncommitted) and **reviewed** (a review checkout whose PR merged or closed). A row whose removal is pending is **removing**, struck through below them, and says what its reaper waits on, its log's latest line (`removal pending · held by ssh tunnel (pid 49072)`, or that its reaper is not running); the TUI reads no git in it meanwhile, since a `git status` there would hold the folder too. Within each repo the rows go active, in review, parked (dimmed), stale, then done and reviewed, dimmed, at the bottom; the header counts parked, done, reviewed and stale. Stale is only flagged: dropping unmerged work stays `grove remove --force` in a shell.
- **MODEL**: the model of each claude in the worktree (`opus-5.5`, `fable-5.1`) and the context its last reply was sent (`92k`), from the end of the claude session's transcript (`~/.claude/projects/*/<session id>.jsonl`, by the session id herdr reports for the pane): its last reply's model, or a `/model` switch made since. Blank, never a guess, with no session id, no transcript, or no reply in its last 256 KB. Nothing is read over the network. The header says what new claudes start on (`new claudes: opus`, `config.json`'s `"model"`, see [`grove model`](#grove-model)), and a claude on another model stands out in blue, with the pane saying `not the default`.
- **RUNNING**: what [`grove task` / `grove serve`](#grove-task) runs in the worktree, wherever it was started, and the TCP ports it listens on, on herdr's 2-second clock: `serve localhost:5051` for a web server, `db :5432` for anything else. Which ports are web servers it asks each port once (per pid): a `HEAD /` to `127.0.0.1` (or `::1`) only, half a second, HTTPS when plain HTTP gets a TLS answer; nothing but http, https or neither is kept. The pane under the board gives each web port as its full URL (`http://localhost:5051/`), a link a click opens in the browser (and plain text Windows Terminal finds by itself), every other port as `:5432`, how long it has run, its pid and whether it runs in a herdr pane.
- **Reading keys**: arrows or `j` / `k` move; `/` filters (repo, folder, ticket, PR, agent; Enter keeps it, Esc clears it); `a` shows only what needs you (an agent blocked or done, failing checks, changes requested); `R` lists the PRs asking for your review (above); `P` lists your own open PRs (above); `e` opens the row's epic and `E` picks one (below); `u` nudges the reviewers of the row's PR (above); `g` groups by repo or not; `s` sorts by repo, attention or folder; `r` reads everything now; `l` shows the log of what it ran; `?` help; `q` quits. Plain keys only, no Ctrl or Alt chord, so none clashes with herdr's.
- **Doing keys.** Everything it changes it changes by running grove (`new-ticket`, `new-quick`, `new-review`, `open`, `close`, `done`, `nudge`, `remove`, `stop`, `add-repo`, `policy`, `setup install`) as a subprocess, or `grove serve` in a herdr pane, after a confirmation that says what will happen, so every check and refusal is the CLI's own; the output goes to the log under the board.
  - `n` new work: pick the repo (its rules beside it; one not cloned is cloned; **+ another repo…** is `add-repo`: a repo known here is cloned and listed, a new one asks its URL, tracker, default change, direct push and scope, and stays yours in `repos.local.json` or goes to everyone by a repos.json PR), then what: an **existing ticket** (its key; with a token the Jira summary, or a GitHub issue's title, suggests the ShortName), a **new ticket** (summary, why and what, then the pack's `newTicketQuestions`), a **quick change** or a **review** (the repo's open PRs, the ones asking for your review first). Then the base (main, or an open worktree's branch: an integration branch) and, optionally, a brief.
  - Enter goes to the row's herdr workspace, or opens one with claude (`grove open`). `o` / `t` open its PR / ticket in the browser; `w` opens the web server it runs (the first, by task, when there are several; the pane lists the others), or says why there is none.
  - `v` serves it: on a row with nothing running, `grove serve` in a new `serve` tab of its herdr workspace (opening the workspace first, with claude, if there is none), where its output shows and Ctrl+C stops it too; on a row with something running, `grove stop`, which closes that tab once the app is down. Inside herdr only; a repo with no serve task and no way to run itself grove knows says so.
  - `f` finishes it: `/finish-ticket` typed into its claude, only while that claude is idle (never into one working, or waiting at a prompt, which it would answer).
  - `c` parks it: on a row in review, `grove close` closes its herdr workspace while its PR waits, its claude idle (above, **Parking**).
  - `m` picks a model: `fable`, `opus`, `sonnet`, `haiku` or another (a full id), typed into its claude as `/model <it>` once that claude is idle (it waits, as `f` does); on a row with no workspace, it opens one with claude on that model (`grove open --model`), after a confirmation. The last choice, **the default for new claudes**, sets `config.json`'s `"model"` (`grove model --default`), or `none` for Claude Code's own: what every claude grove starts from then on gets, while open ones keep theirs.
  - `x` removes it: a review checkout any time; a ticket's or quick change's only once its PR merged and nothing is uncommitted (never `--force`: discarding work stays a command you type). If something still holds it, it says what and asks before `--close-holders`. On a row whose removal is pending, it says what holds it and asks to run `grove remove <repo> <folder> --close-holders`: the CLI's own refusals apply (only the allowlist is stopped, an ssh tunnel only with nothing connected).
  - `X` prunes: every done and reviewed row in one confirmation, each removed as `x` would (`grove remove`, never `--force`), one after another. One that `x` would refuse (grove tui runs inside it, its removal is already pending) is listed with why and skipped, and so is one still held open (`x` it alone to close what holds it); a note at the end says what went. Without a Jira token, one brief takes the removed tickets to Done through the launcher's claude.
- **The epic screen** (`e` on a row that is an epic's integration branch, or a step cut from one; `E` from anywhere picks one of the epics recorded in the repos here): one Jira epic as a live plan, from [`grove epic --json`](#grove-epic)'s reader. Above, the epic's key, summary and status, its integration branch with ahead / behind main, the integration PR and its state, `N of M steps done` and the next step to start (a Backlog step whose WAITS ON are all Done). Then one row per child in Jira's rank order: KEY (`*` the branch ticket), STATUS, WORKTREE, AGENT, PR (state, review, `conflicts` when GitHub cannot merge it, `→ <base>` when it goes elsewhere than it should), WAITS ON (the steps it "is blocked by", one not Done in yellow) and SUMMARY; worktrees cut from the branch that are no child under a rule. Jira and GitHub on the board's 60-second clock (`r`: now), agents on herdr's 2 seconds. **Enter** works on the row: on a step not started, its ShortName (from its summary) and a confirmation of what `grove epic <EPIC> --start` does (cut from the branch, Jira to the start status, a workspace whose claude is briefed on the step), which first says, in yellow, which steps it waits on that are not Done (confirmed, it runs with `--anyway`); on a started one, its herdr workspace, as Enter on the board; on a Done one, nothing to start, so a choice: its PR, its ticket, or a **follow-up**, a quick change cut from the integration branch (`grove new-quick ... --base <branch>`, after a ShortName, an optional brief and a confirmation) for more work on what the step merged while the epic's result is dialed in; it shows under the rule. When every step is done the header says so and that the epic is ready when the result satisfies you (`/epic finish` in the epic tab marks the integration PR ready). **`a`** adds a step, as does Enter on the trailing **`+ add a step`** row: its summary, an optional box for why / what / done when (lines under `Why:`, `What:`, `Done when:`; skipped, the template stands), which step it comes after (default the last open one; "last" for none), and a confirmation of what [`grove epic --add`](#grove-epic) creates; the screen reads the plan again with it, and then offers to have the **epic tab** flesh it out: the integration branch's workspace is focused (opened with `grove open` if none is) and its claude briefed to read the step, ask you what it is about, take the screenshots you paste there (grove tui cannot take an image) and rewrite the description, or the ticket in the browser. **`m`** merges a step's PR into the branch (`grove epic --merge`), after a confirmation of each stage that says first, in yellow, when the PR is not approved yet or its checks are running (confirmed, `--anyway`); a draft, conflicts, failing checks or changes requested are refused with the reason; once merged it offers to remove the step's worktree (`grove remove`). **`d`** marks a step Done in Jira only (`grove epic --done`): one done on the branch itself, with no PR of its own; one whose PR is open is said first. **`s`** sorts out a row that is no plain step: a child that is not a step (the ticket that triggered the epic) is closed as covered (`--done`) or taken out of the epic on its ticket (Parent → none, in the browser), and a worktree cut from the branch that is no child is kept as a follow-up or gets a step added for it (its summary from its PR or folder). The detail pane's `Keys` line says what `m`, `d` and `s` do on the row. `t` / `o` open its ticket / PR, `u` nudges its PR's reviewers as on the board, `b` or Esc goes back. On the board itself, an integration branch's BASE cell says its epic (`epic PROJ-200`), the rows cut from it (steps and follow-ups, their BASE `↳ <branch>`) sit nested under it, and the detail pane's `Epic` line names the epic with its summary and status.
- **Claude does what needs judgment or the Atlassian MCP.** A new ticket is created by the launcher's claude (a claude in `<dev>`; `grove tui` opens a `launcher` workspace if none is), by the Jira conventions in `<dev>/CLAUDE.md` (from the pack's `dev/conventions.md`), then started with `/start-ticket`. Without a Jira token, the new worktree's claude moves its ticket to the start status, and the launcher's moves a removed one to the done status. A brief is a file in `~/.grove/briefs/`; the TUI types `Read your brief at <file> and follow it.` into the claude through herdr once it is idle (it waits up to 5 minutes, and says where the brief is if none takes it). Outside herdr it writes the brief and says so instead.
- **`p` repos** (also `grove ui`): every repo known here (`repos.local.json`, `repos.json`) with whether this environment works with it, its base clone against `origin/main` (as last fetched), its worktrees, where its rules come from (`repos.local.json`, `repos.json`, `repos.json+local` for a `repos.json` repo overridden here, or `config.json` for an old entry not yet moved), its tracker, default change and direct push, and any open repos.json PR changing it; above, `config.json`, `repos.local.json` and whether the managed files and git config match. Space turns a repo on or off here (`policy --here`); `e` edits its rules: its entry in `repos.local.json`, or a `repos.json` repo's for this environment only (`repos.local.json`) or for everyone (a repos.json PR); `u` undoes this environment's override of a `repos.json` repo; `a` adds a repo; `c` clones one; `p` pulls every base clone that is behind (on main and clean only); `f` fetches them; `i` runs `grove setup install`; Enter shows its worktrees on the board; `b` or Esc goes back.
- **Linked machines**: other machines' groves on the same board, each through the grove bridge that machine runs ([grove-mobile](https://github.com/bareridge/grove-mobile)'s, bridge protocol 1: `wss://<machine>/ws`, the same host API the phone app speaks, one connection per machine and no relay). Which machines is yours, never the engine's: `peers.local.json` beside `repos.local.json` (never committed; `GROVE_PEERS` names another file), `{"peers": [{"name": "Lab", "url": "wss://lab.<tailnet>.ts.net/ws"}]}`, each with `name` (1 to 24 characters, unique), `url` (`wss://host/ws`, or an `https://` address or a bare `host[:port]`, both meaning `wss://<it>/ws`; `ws://` for a test on loopback) and optionally `color` (`#rrggbb` for its badge), `badge` (the badge's text, else its name), `groves` (only these of its grove ids, e.g. `["wsl"]` to leave out the grove that is this machine itself when its own bridge serves both) and `enabled` (`false` keeps it listed, unlinked). Authentication is the bridge's: through `tailscale serve`, so this machine must be on the tailnet as a login the bridge allows; nothing is sent but the connection. With a peer linked the board gets a MACHINE column (this machine's rows say its name), each repo group is per machine (`▾ Lab · app (3)`), and a `machines` line in the header gives each one's health: `● Lab 6` online with its rows, `○ Desk offline 2m: no answer`, `✕` refused (a `401` / `403`: not through tailscale serve, or a login it does not allow; retried every minute) or too old (no protocol 1). A machine away is retried with backoff (0.5 s doubling to 15 s), its rows gone until it is back. **`M`** shows every machine, this one only, then each other one in turn; `/` filters by machine name too, and `r` asks every bridge to read its board now. On another machine's row the detail pane says what its bridge says (ticket, PR with checks and review, ahead / behind, its agent's panes, model, what runs), and the keys act there, through that bridge, each after the same confirmation as here: **Enter** shows its agent's pane here, live (herdr's screen streamed by the bridge, read-only, never resizing the desktop's pane, drawn through a terminal emulator), with a line to type into it (Enter sends it, an empty Enter presses Enter) and **Tab** to pass keys straight through (arrows, Enter, Esc, digits: a dialog's choices; Tab again to type, Esc back to the board); with no workspace open there, Enter first runs `grove open` on that machine. `o` / `t` open its PR / ticket here; `f` types `/finish-ticket` into its idle agent; `m` runs `grove model` there; `c` parks it (`grove close`); `x` removes it (`grove remove`, merged and clean only, as here); `v` stops what runs in it (`grove stop`); `n` asks which machine first, and on another one starts a quick change, an existing ticket or a review there. `e`, `u`, `X` and starting `v` stay this machine's. It needs websockets and pyte, dependencies of the `grove` install since this came in: an install from before says so in the header (`uv tool install --editable --reinstall <dev>/<pack repo>/main/grove`), and the board runs as before.
- The pack's logo (`pack.json`'s `"logo"`) fills the top when the terminal has room (110 columns and 40 rows); otherwise it is one line, and without one, grove's name. The page keeps the terminal's own background.
- It needs textual, a dependency of the `grove` install since this command came in: an environment installed before it runs every other command as before, and `grove tui` there says to reinstall (`uv tool install --editable --reinstall <dev>/<pack repo>/main/grove`).

### `grove open`
`grove open [[<repo>] <folder>] [--model <model>] [--agent <agent>] [--no-focus]`: inside herdr only, switch to the worktree's herdr workspace (`<folder> (<repo>)`), or open one there with claude in it and switch to it (`--no-focus`: open it without switching, and leave one already open as it is; auto review uses it). `<folder>` is the worktree's folder, or a ticket key naming exactly one (`grove open work-app PROJ-123`); with neither argument, the worktree it runs in. `--model` is the model an agent it starts gets, as for `new-ticket`; `--agent` the agent it starts, else the one started there before ([Agents](#agents-claude-code-opencode-antigravity)). `grove tui`'s Enter runs it.

### `grove nudge`
`grove nudge <repo> <number> --message <text>`: post `<text>` as a comment on your PR (`gh pr comment`; `<repo>` a repo's name here or `<owner>/<name>`) and record when in `~/.grove/my-prs.json`, so `grove tui` flags the PR `nudged Nd ago` and waits `reviewNudgeDays` working days again before flagging it `waiting`. `grove tui`'s `u` drafts the text (the reviewers asked by `@login`, how long it has waited) and runs this once you confirm it; nothing is posted otherwise.

### `grove done`
`grove done <ticket>...`: move Jira tickets to Done once their PR merged, touching no worktree (`grove remove` still removes it later, and finds the ticket Done already: Jira's move to Done is then a no-op, said as such). Needs `JIRA_EMAIL` / `JIRA_API_TOKEN`; the skills move tickets through the Atlassian MCP instead. A GitHub issue (`GH-12`) is refused: its PR's `Closes #12` closes it, or `grove remove` does. `grove tui` runs it when it sees your PR merge and you confirm.

### `grove close`
`grove close [[<repo>] <folder>]`: inside herdr only, close the worktree's herdr workspace (`<folder> (<repo>)`) and leave the worktree as it is: parking a change whose PR waits on review. It refuses while an agent there is working or waiting at a prompt, and from a pane inside that workspace. `grove open` brings it back (`claude --resume` there picks up its session). `<folder>` as for `grove open`. `grove tui`'s `c` runs it.

### `grove model`
`grove model [<model> [[<repo>] <folder>]] [--default <model>|none]`: the models the claudes run, and the one new ones start on.
- **Why.** Claude Code saves a `/model` choice as its own default (`~/.claude/settings.json`'s `"model"`), so upgrading one session to Fable makes every claude started afterwards, in any worktree, start on Fable too. With a default in `config.json`, every claude grove starts (`new-ticket`, `new-quick`, `new-review`, `open`, and the TUI's keys that open a workspace) gets `claude --model <it>`, which wins over that file: a `/model` switch stays in the session it was made in.
- `grove model`: the default (`New claudes start on opus`, or that there is none) and, with herdr running, each open worktree's claudes with the model each runs and its context, read as the TUI's MODEL column is (below); `?` for one with no reply yet.
- `grove model --default <model>`: write `"model": "<model>"` to `config.json` (`opus`, `sonnet`, `haiku`, `fable`, or a full id such as `claude-opus-5-5[1m]`; grove checks nothing but passes it on, so a name Claude Code rejects shows when the next claude starts). Open claudes keep theirs. `--default none` drops it: Claude Code's own default again.
- `grove model <model> [[<repo>] <folder>]`: inside herdr, type `/model <model>` into the claude in that worktree's workspace, only while it is idle (one working or waiting at a prompt is refused: let it finish, or answer it). With no agent there but a workspace, it says so; with no workspace, it opens one with its agent on that model, as `grove open --model` does. An OpenCode there is refused: it picks a model in its own picker, not by name. The worktree as for `grove open`: a folder or a ticket key, or the one it runs in.

### `grove deps`
`grove deps [[<repo>] <folder>]`: apply the repo's [worktree setup](#worktree-setup) again to a worktree that exists: its `.venv` (finished in place when one is there), the `copy` files it lacks, npm. For a worktree whose setup failed or was interrupted, or after its dependency files changed; a review checkout installs exactly what its lockfiles say. `run` steps are not repeated. With neither argument, the worktree it runs in; `<folder>` as for `grove open`. It fails, saying what, while anything is still incomplete. A failed setup step in `new-ticket`, `new-quick` or `new-review` leaves no half-built `.venv` (which would look finished to everything after it) and is repeated at the end of their output, pointing here.

### `grove task`
`grove task [<name> [<args>...]]`: run one of the repo's tasks in the checkout it runs in (a worktree, or main); with no `<name>`, list them and where each comes from. A task is a script that makes working with one repo easier (start the app, seed a database, open a tunnel) and does not have to live in that repo. grove names none: it looks for `<repo>/<name>.<ext>`, most specific first, in each folder `"tasks"` lists in `config.json` (this machine's, in order, often a folder in a developer's own repo), then in the pack's `tasks/` (the team's; [examples/pack/tasks](examples/pack/tasks/README.md)). On Windows `.ps1` (run with `powershell -NoProfile -ExecutionPolicy Bypass`), `.cmd`, `.bat` and `.py`; elsewhere `.sh`, `.py` and executables. Names starting with `_` or `.` are helpers. Everything after `<name>` goes to the task. It runs in the foreground in the checkout with Ctrl+C switched on (a herdr pane starts programs with it switched off, so a server run there could not be stopped) and `GROVE_REPO`, `GROVE_CHECKOUT`, `GROVE_BASE` (the base clone, where data lives) and `GROVE_TASK` set; grove exits with its code.

```json
{ "profile": "team", "tasks": ["C:/dev/my-tools/main/grove-tasks"] }
```

### `grove serve`
`grove serve [<args>...]`: start the checkout's app: the repo's task called `serve` (`grove task serve`), or, without one, the repo's own way to run itself, by its ecosystem's convention: `.wp-env.json` (`npx wp-env start`), a compose file (`docker compose up`), `package.json`'s `dev` or `start` script. `<args>` go to it.

### `grove stop`
`grove stop [[<repo>] <folder>] [--task <name>]`: stop what `grove task` / `grove serve` runs in a checkout (with neither argument, the one it runs in; `<folder>` may be `main`), every task there or only `--task`'s. While a task runs, `~/.grove/running/` holds a note of it (checkout, task, pids, herdr pane), which `grove task` and `grove tui`'s RUNNING read; a note left by a grove that was killed is ignored. A task in a herdr pane gets Ctrl+C typed into that pane, the same as pressing it, and is ended if it is still up 10 seconds later; one outside herdr has its processes ended. A pane `grove tui` opened for it (`v`) is closed once it is down.

### `grove holders`
`grove holders <path>`: the processes with a working directory (or a program) inside `<path>`, with their parent, so you can tell which tab holds a worktree open.

### `grove policy`
`grove policy [<repo>] [--init-local]`: each repo's policy (`scope`, `tracker` as `jira:PROJ`, `github:<owner>/<name>` or `none`, `defaultChange`, `directPush`, `protected`, `autoReview`, `ticketsFolder`) with defaults filled in and where it comes from (`FROM`: `repos.local.json`; `repos.json`; `repos.json+local`, a `repos.json` repo overridden in `repos.local.json`, each overridden key listed beside its `repos.json` value; or `config.json`, an old entry not yet moved); then, when a repo shown is tracked in Jira, the pack's Jira ([Packs](#packs)): its site, cloudId, MCP tool prefix and the status name of each role (start, review, done, declined), which the skills read rather than carry; then each repo's [worktree setup](#worktree-setup) (`copy`, `python`, `node`, `run`, `runInReview`), with the layer each value came from: `built-in`, `profile <name>` or `config.json`. `--init-local` brings `repos.local.json` up to date and says what it changed: written from `repos.example.json` if there is none (without the repos `repos.json` lists); an entry missing keys `repos.json` used to give it gets them from `repos.example.json` (grove warns about such an entry until then; `protected`, `autoReview` and `ticketsFolder`, added since, are opt-in and never filled in); and `config.json`'s old full entries move into it, leaving their names in `config.json`'s list (an `"off"` one is left out, so it stays off). Run again, it changes nothing.

`grove policy <repo> --set key=value ...` changes one repo's policy (`scope=work|personal`, `tracker=jira:<PROJECT>|github:<owner>/<name>|none`, `defaultChange=ticket|quick`, `directPush=true|false`, `protected=true|false`, `autoReview=true|false`, `ticketsFolder=<folder>|none`; `--set` repeats). A repo of your own has its entry in `repos.local.json` changed in place (an old entry in `config.json` moves there). A `repos.json` repo's change is an override in `repos.local.json`, this environment only, keeping just the keys that differ from `repos.json` (setting one back drops it; an entry left with nothing goes). No tracker makes the default change quick. `--share` proposes the `--set` values for everyone instead: a commit to `repos.json` in `<dev>/<pack repo>/quick-Policy-<repo>`, pushed, with a PR (as `grove ui` does). `--reset` drops the repo's `repos.local.json` override. `--here on|off` works with the repo in this environment or not: its name in `config.json`'s list (an old entry there: `"off": true`); nothing is cloned or deleted (`grove add-repo` clones). `grove tui`'s repos screen runs these.

### `grove info`
`grove info [--json] [--name <text>|none]`: who this grove is, one `<dev>` folder with its repos, worktrees, herdr and trackers. A client working with several groves (grove-mobile: a work PC, WSL on the same PC, another person's machine, one bridge each) tells them apart by it. It reads this machine only, nothing over the network.
- `grove info`: the same, one line each, for a person.
- `--json`: one JSON document on stdout and nothing else (a warning goes to stderr): `version` (1, the `info` contract), `name` (the display name: `config.json`'s `"name"`, else `<host> (<environment>)`, such as `WORKPC (Windows)` and `WORKPC (WSL)`), `environment` (`windows`, `wsl`, `linux` or `macos`), `host` (the machine's name), `dev_root`, `pack` and `pack_path` ([the pack](#packs), as grove resolves it: the folder holding this machine's `config.json` and `repos.local.json`, named for its repo when it is a base clone), `grove_version` (`pyproject.toml`'s version plus the installed checkout's short commit, `1.0.0+54b22eb`), `contracts` (the JSON documents it speaks and their versions, `{"board": 1, "epic": 1, "info": 1, "handoff": 1, "plugins": 1}`: a new field is no new version, a field that goes or changes meaning is), `jira` (the pack's Jira, as `grove policy` shows it: `site`, `cloudId`, `mcp`, each `null` when unset, and `statuses`, the name of each role), and `features`, what it can do here, absent or false rather than guessed: `trackers` (the trackers of the repos with a base clone here, of `jira`, `github`, `none`), and `epics` (a Jira-tracked repo, a Jira site and `JIRA_EMAIL` / `JIRA_API_TOKEN`, or a GitHub-tracked repo and `gh`), `herdr` (a herdr server answering), `tasks` (`repos`: each repo's [task](#grove-task) names) and `serve` (`repos`: those with a `serve` task; `grove serve` may still find a checkout's own way to run), and `handoff` (continuing a change pushed from another machine: [`grove handoff`](#grove-handoff) there, `--from-branch` here; git alone, so always available), each `{"available": ..., "why": ...}` with `why` saying what is missing, and `plugins` (the pack's [plugins](#plugins), a list, each with `available` and `why`); and `commands`, each command this grove takes with its options (`"new-quick --base --from-branch --model --note"`), so another grove or a program can tell what it may ask of this one. `board --json` and `epic --json` start with the same object as `grove`.
- `--name <text>`: set this grove's display name, `config.json`'s `"name"`; `--name none` drops it, back to the default.

### `grove setup`
`grove setup [status|install|capture]`:
- `status` (the default): which managed files (`<dev>/CLAUDE.md`, `<desk>/CLAUDE.md`, `.gitignore_global`, the skills) differ between the engine and pack and the machine (`outdated` or `edited`), the pack's submodules that are not as the pack pins them (moved, not initialised, dirty, unpushed), which repos have no base clone yet, and any old shim or profile. Writes nothing.
- `install`: copy the managed files into place (backing up live edits first), set the global git config (`submodule.recurse` among it), clone missing base clones.
- `capture`: copy live edits back: the managed files into the engine, a part such as the conventions into the pack. Refused into a base clone, and into the engine inside a pack (its `grove/` submodule): run `GROVE_PACK=<pack> uv run grove setup capture` from a worktree of the engine, and a conventions edit from a worktree of the pack.

See [Changing the setup](#changing-the-setup) for both directions.

### `grove ui`
`grove ui`: at a terminal, `grove tui` on its repos screen ([above](#grove-tui)), which does all of the below and more. With piped input (a script), or where textual is not installed yet, the line-by-line menu over the commands above (not for agents):
- **Repos**: every repo known here (`repos.local.json`, `repos.json`), whether this environment works with it, its base clone and worktrees; review a PR (`new-review`) and remove a review (`remove`).
- **Up to date?**: each base clone against `origin/main`, open worktrees, managed files and git config, with pull all, clone missing, install.
- **Settings**: toggle repos in `config.json` (in place), add a repo (`add-repo`), edit a repo's policy: its entry in `repos.local.json`, in place; a `repos.json` repo's is committed in `<dev>/<pack repo>/quick-Policy-<repo>` with a PR (or printed only), never in main, or saved for this environment only in `repos.local.json`.

## Changing the setup

Two repos are involved, and each change goes to the one it belongs to:

- **The engine** (this repo): `grove.py`, `grove_tui.py`, the skills, `dev/CLAUDE.md`, `desk/CLAUDE.md`, `dev/.gitignore_global`, the docs. A PR here ([Working on the engine](#working-on-the-engine)); it reaches a pack when the pack bumps its `grove/` pin.
- **The pack**: `pack.json`, `repos.json`, `repos.example.json`, `dev/conventions.md`, `profiles/`, `tasks/`, the logo. A quick change in the pack's repo, like any other repo's.

Your repos, their policy, which ones this machine works with and this machine's worktree setup are neither: `repos.local.json` and `config.json` (or `grove add-repo`, `grove policy --set`). Sharing an entry in `repos.json` for everyone goes through a PR in the pack; `grove add-repo --share` and `grove policy --share` open it.

- **Edit in the repo, then push to the machine:** change the file in a worktree, run `GROVE_PACK=<pack> uv run grove setup install` from that worktree, and open the PR.
- **Edit live, then pull into the repo:** tweak a skill or `CLAUDE.md` in place, run `GROVE_PACK=<pack> uv run grove setup capture` from a worktree of the engine, review the diff, and open the PR. capture writes the managed files into the engine it runs from, and an edit to the conventions into the pack (`GROVE_PACK` naming a worktree of the pack, since its base clone is never edited). The installed `grove setup capture` refuses: it runs the pack's `grove/` submodule, which is never edited.
- `grove setup status` shows which managed files differ between the repo and the machine (`outdated`: the live file is a version from the repo's history; `edited`: it has edits no committed version has, which `capture` would keep), the pack's submodules not as it pins them, which repos this machine works with have no base clone yet, and any old shim or PowerShell profile. It never writes anything.
- A change reaches the other environment once it merges and that side pulls the pack (moving `grove/`) and runs `grove setup install`.

`<dev>/CLAUDE.md` is installed as one file, the same in every environment, from two: the engine's `dev/CLAUDE.md`, the practice and the workflow, and the pack's `dev/conventions.md`, the team's repos, Jira and Confluence conventions. A line in `dev/CLAUDE.md` that is exactly `<!-- grove: include dev/conventions.md -->` is replaced by that file's text, so the installed file has no marker and reads as one (one level: a part's own include lines are not expanded). A pack without that file stops `setup` with the reason. `status` compares the assembled text with the live file, and a version is `outdated` when it is the assembly at any commit of either repo. `capture` puts a live edit back into the file it belongs to: unchanged text around it decides, and an edit touching a paragraph goes with that paragraph's file. An edit it cannot place, such as a new section added right where the two files meet, could belong to either: capture then writes neither file, says which line it means, and leaves the edit to be made by hand. It is not an `@import` on purpose: an import from `<dev>/CLAUDE.md` resolves outside each worktree and Claude Code would ask to approve it in every new worktree.

On `install`, a target that differs from the repo is replaced. If it is a version from the repos' git history (any branch or tag), nothing would be lost and no backup is made. If it has edits that are in no committed version, the live copy is first backed up to `~/.grove/backups/<timestamp>/` (on Windows `%USERPROFILE%\.grove\backups`), one set per install run, keeping its path under `dev/`, `desk/` or `home/`, never beside the file; install says what it backed up and keeps the 5 newest sets. To keep such edits in the repo instead, run `capture` from a worktree before `install`.

### Working on the engine

The engine is a repo like any other under `<dev>`: `<dev>/grove/main` is its base clone, and a change gets a worktree (`grove new-quick grove <ShortName>` makes `<dev>/grove/quick-<ShortName>`), a branch and a PR here. Never edit the engine inside a pack's `grove/` folder: `grove setup status` flags a dirty or unpushed submodule there.

- The `grove` command runs the pack's `grove/`, so in an engine worktree run its own copy: `GROVE_PACK=<dev>/<pack repo>/main uv run grove <command>` (`uv run` builds the worktree's `.venv`). A checkout of the engine with no pack above it and none named refuses every command and says how to name one. Set `GROVE_DEV_ROOT` to a scratch folder to keep a trial away from real repos.
- `examples/pack` is a pack too: `GROVE_PACK=examples/pack uv run grove info --json` runs the engine against it.
- A merged change reaches a pack when the pack bumps its pin: a one-line PR there (`git -C grove checkout <commit>`, commit `grove`). Tag a release when several packs should move together.

## Tests

`tests/` runs the real `grove.py` end to end, each test in its own scratch folder: a dev root, a bare repo standing in for GitHub, a fake home and git config, and a `gh` stub, so nothing reaches GitHub, Jira or herdr and no real repo or setting is touched. They run against a fixture pack, `tests/pack/` (a made-up team: `acme`, `PROJ`, `team-pack`, `jira.example.invalid`), laid beside the sandbox's `grove.py` as a checkout had it before the engine had its own repo, which keeps that layout tested; `tests/test_pack.py` also runs the engine as a pack's `grove/` submodule. Nothing in this repo names a real team: `test_names_no_team` scans every file. From a worktree of this repo:

```
uv run pytest
```

They run in parallel (pytest-xdist, `addopts` in `pyproject.toml`), one worker per core up to 8. **What takes time is launching `git` and `python`**, not the tests: grove runs git a dozen times per command, and on a Windows PC with real-time antivirus each launch is scanned, which caps the machine at a few dozen launches a second however many workers run. So the workers stop at 8, every wait in a TUI test is a generous deadline rather than a count of polls, a repo and the board's whole world of repos and worktrees are built once per worker and copied for every later test (`tests/conftest.py`, "Process launches are the cost"), and **`grove tui`'s tests run on a world that is data** (`tests/fake_board.py`), so a TUI test is a few file writes and no process at all. What proves the fake world honest is kept end to end: `tests/test_board.py` pins `grove board`'s output over the real readers and asserts the fake world gives the same rows. For the inner loop run one file or `-k <name>` (`uv run pytest tests/test_epic.py`) and `uv run pytest --lf` for the last failures; `uv run pytest -n 0` runs everything one at a time.

A pull request (and a push to main) runs the same on Windows, Ubuntu and macOS (`.github/workflows/test.yml`), skipping changes to Markdown and `docs/` only, and checks that the example pack is valid: `grove info --json` with `GROVE_PACK` at `examples/pack`. What still differs by platform is asserted in one place, `PLATFORM` in `tests/test_info.py`: only `core.autocrlf`.

## What is deliberately not here

- **Any environment's details.** Repos, Jira site and statuses, conventions, profiles, tasks and logos are each pack's.
- **Personal Claude Code settings** (`~/.claude/settings.json`, `settings.local.json`): per-person preferences, permission allowlists and machine-specific hooks.
- **Credentials.** No Jira token, no GitHub token, no `.env`, and no `config.json` (per-machine, in the pack's base clone, never committed).
- **Repo-specific rules.** Each repo's CLAUDE.md, AGENTS.md and README live in that repo.
