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
| `.gitignore` | Keeps this machine's own `config.json`, `repos.local.json`, `peers.local.json` (the other machines `grove tui` links to) and the engine checkout `grove/` out of git. |
| `grove/` | Not here yet: a gitignored clone of the engine on the channel `pack.json`'s `"engine"` names (below). |

## pack.json

Every key is optional; without one, the built-in default applies, and it names no team.

| Key | Here | Built in | What it does |
|---|---|---|---|
| `repo` | `"my-pack"` | the repo the pack is a checkout of | The pack's repo under `<dev>`: whose base clone holds this machine's `config.json` and `repos.local.json`, and where `--share` opens its `repos.json` PR (`quick-AddRepo-<name>`, `quick-Policy-<name>`). |
| `engine` | `{"channel": "stable"}` | none (submodule or local checkout) | Which engine release the pack follows: `{"channel": "stable"}` (default here: latest `vX.Y.Z` tag), `{"channel": "edge"}`, or `{"tag": "v1.2.1"}` to hold at one release. Updated on the machine with `grove update` (`grove update --to vX.Y.Z` goes back), with no commit or PR in the pack. Optional `"url"` documents the engine clone URL. |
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
3. **Clone the engine into `grove/`** (gitignored by `.gitignore` above): `git clone <the engine's repo URL> grove` in `<dev>/<name>/main`, then check out the latest release tag (e.g. `git -C grove checkout v1.2.1`) or leave it for `grove update` to move. A pack that prefers a git submodule can still use `git submodule add <the engine's repo URL> grove` and omit `"engine"` from `pack.json`.
4. **Make it yours**: `pack.json` (your engine channel or held tag, Jira, GitHub org, default policy), `repos.example.json` (your repos and their policy; keep an entry for the pack's own repo), `dev/conventions.md` (your conventions; keep the file, even short). Commit and push.
5. **Install the command** from the engine inside the pack: `uv tool install --editable <dev>/<name>/main/grove --constraints <dev>/<name>/main/grove/constraints.txt`. Editable, the command runs that checkout, so `grove update` updates grove in place.
6. **Lay down the setup**: `grove setup install` writes `<dev>/CLAUDE.md`, `<desk>/CLAUDE.md` and the skills, sets the global git config and clones the repos this machine works with. `grove setup status` shows it all, says when a newer release is out on your channel, and flags a dirty checkout or mismatch with a held tag (or submodule pin).

Without `grove/` inside the pack (a trial, or an engine checkout of your own), `GROVE_PACK=<the pack folder>` or the folder's path on the first line of `~/.grove/pack` points grove at the pack.

**Updating the engine** (when following `"channel": "stable"` or `"edge"`) is one command on the machine, with no commit, PR or CI run in the pack: `grove update` fetches the newest release on the channel, checks it out, reinstalls the command when `pyproject.toml`, `constraints.txt` or `uv.lock` changed, runs `grove setup install`, and prints what changed. `grove update --to vX.Y.Z` goes back to an earlier release. To hold at a release, set `"engine": {"tag": "v1.2.1"}` in `pack.json` (changing that line is the only change to the pack).

**Changing the engine** is never an edit inside a pack's `grove/` folder: it is a PR to the engine's own repo, from a worktree of it under `<dev>`, run there with `GROVE_PACK` naming your pack. `grove setup capture` refuses to write into the pack's `grove/` checkout for the same reason.
