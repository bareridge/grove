# An example pack

grove is the engine; a **pack** is one environment's configuration: a team's, or one person's. This folder is a pack to start yours from. It runs as it is (`GROVE_PACK=<this folder> grove info --json`, as the engine's CI checks), with neutral values to replace.

| File | What it is |
|---|---|
| `pack.json` | The pack's settings over grove's built-in defaults (below). |
| `repos.example.json` | The repos a new machine starts with, and their policy: grove writes a missing `repos.local.json` from it. Committed, changed by PR. |
| `repos.json` | Entries the same for everyone, shared by PR (`grove add-repo --share`, `grove policy --share`). Empty to start. |
| `dev/conventions.md` | Your team's conventions (its repos, Jira, Confluence), put into `<dev>/CLAUDE.md` at the engine's `<!-- grove: include dev/conventions.md -->` line by `grove setup install`. The rest of that file, `desk/CLAUDE.md` and the skills are the engine's. |
| `profiles/` | Worktree setup a developer can choose (`profiles/README.md`). |
| `tasks/` | Scripts run by `grove task` / `grove serve` in a checkout of a repo (`tasks/README.md`). |
| `.gitignore` | Keeps this machine's own `config.json`, `repos.local.json` and `peers.local.json` (the other machines `grove tui` links to) out of git. |
| `grove/` | Not here yet: the engine, added as a git submodule when you make your pack (below). |

## pack.json

Every key is optional; without one, the built-in default applies, and it names no team.

| Key | Here | Built in | What it does |
|---|---|---|---|
| `repo` | `"my-pack"` | the repo the pack is a checkout of | The pack's repo under `<dev>`: whose base clone holds this machine's `config.json` and `repos.local.json`, and where `--share` opens its `repos.json` PR (`quick-AddRepo-<name>`, `quick-Policy-<name>`). |
| `jira` | `site` `"jira.example.com"`, no `cloudId` or `mcp`, Jira's usual `statuses` | no site, no cloudId, no MCP named, statuses `In Progress`, `In Review`, `Done`, `Declined` | Your Jira. `site`: grove's REST calls and ticket links (the `JIRA_SITE` variable still wins); without one grove never calls Jira and shows a key without a link. `cloudId` and `mcp` (the Jira MCP server's tool prefix, `mcp__<server>__`): what the skills and briefs reach Jira through. `statuses`: your project's status for each role a ticket passes through, `start` (work begun), `review` (its PR is open), `done` (merged) and `declined`. The skills name a status by its role and read the names from `grove policy` / `grove info --json`. |
| `githubOrg` | `"my-org"` | none: `add-repo` asks for the URL | The owner of a new repo's default URL, `https://github.com/<org>/<name>.git`. |
| `defaultPolicy` | `{"tracker": "none", "defaultChange": "quick"}` | no tracker, so quick changes | The policy of a repo whose entry leaves `tracker` or `defaultChange` out, and `add-repo`'s defaults. `tracker` is `jira:<PROJECT>` or `none`. A team on Jira sets `{"tracker": "jira:PROJ", "defaultChange": "ticket"}`. |
| `newTicketQuestions` | none | none | Questions `grove tui` asks about a new ticket before handing it to the launcher: each `{"ask", "trackers" (default all), "instruction" (what the launcher's claude is told when creating the ticket), "options": [{"value", "label", "detail", "brief" (the brief's line for that answer), "confirm" (a note in the confirmation)}]}`, two or more options. For example, a question that puts billing work under its epic. |
| `logo` | none | grove's name in plain text | A Python file in the pack with `PIXELS`, `CODES`, `PALETTE` and `LINE`: `grove tui`'s header. |
| `plugins` | none | none | Programs a client (Grove Mobile's bridge) may run for this grove, each `{"id", "name", "command": [program, args...], "contract": 1}`, such as `{"id": "lichen", "name": "Lichen", "command": ["grove-lichen"], "contract": 1}`. grove never runs them; `grove info` lists them and whether each program is on PATH. The engine's README (Plugins) has the contract. |

A `pack.json` grove cannot read, or a key of the wrong shape, stops every command with the reason rather than falling back quietly.

## Start your own pack

1. **Make the pack's repo** (on GitHub: `<org>/<name>`) and clone it as `<dev>/<name>/main`, where `<dev>` is the folder that holds your repos (`C:\dev`, `~/dev`). grove takes `<dev>` from where the pack is.
2. **Copy this folder in**: everything here, `.gitignore` included, into `<dev>/<name>/main/`. Set `pack.json`'s `repo` to `<name>`.
3. **Add the engine as the `grove/` submodule**, pinned to the commit you want: `git submodule add <the engine's repo URL> grove` in `<dev>/<name>/main`, then `git -C grove checkout <tag or commit>` if not its latest.
4. **Make it yours**: `pack.json` (your Jira, GitHub org, default policy), `repos.example.json` (your repos and their policy; keep an entry for the pack's own repo), `dev/conventions.md` (your conventions; keep the file, even short). Commit and push.
5. **Install the command** from the engine inside the pack: `uv tool install --editable <dev>/<name>/main/grove`. Editable, the command runs that checkout, so pulling the pack updates grove too.
6. **Lay down the setup**: `grove setup install` writes `<dev>/CLAUDE.md`, `<desk>/CLAUDE.md` and the skills, sets the global git config (`submodule.recurse` among it, so `git pull` moves `grove/` to the commit the pack pins) and clones the repos this machine works with. `grove setup status` shows it all, and flags a `grove/` that is off its pinned commit, dirty, or holds commits pushed nowhere.

Without the submodule (a trial, or an engine checkout of your own), `GROVE_PACK=<the pack folder>` or the folder's path on the first line of `~/.grove/pack` points grove at the pack.

**Updating the engine** is a one-line change to the pack: in a worktree of the pack (a quick change), `git -C grove fetch` and `git -C grove checkout <tag or commit>`, commit the new pointer, open the PR. Once it merges and main is pulled, every machine runs the new engine.

**Changing the engine** is never an edit inside a pack's `grove/` folder: it is a PR to the engine's own repo, from a worktree of it under `<dev>`, run there with `GROVE_PACK` naming your pack. `grove setup capture` refuses to write into the pack's submodule for the same reason.
