# grove-bridge

> **Where this lives.** The bridge is part of [grove](../README.md) now (`bridge/`, with `docs/bridge-protocol.md`, `protocol/`, `python/`, `scripts/` and `test/` at the repo's root, `package.json` and `bun.lock` too, so a git URL for this repo still installs it as `grove-bridge`: `node_modules/grove-bridge/bridge/main.ts`). It used to be a repository of its own (grove-bridge, still private; its history did not come over). Paths below are from the repo's root unless they say otherwise.

The Grove Bridge: one small daemon per machine that serves that machine's groves and herdr over one WebSocket, [Bridge Protocol v1](../docs/bridge-protocol.md). It is the remote host API every Grove client speaks:

- **Grove Mobile** ([bareridge/grove-mobile](https://github.com/bareridge/grove-mobile)): the web app and the native Android app.
- **The Grove TUI's linked machines** ([bareridge/grove](https://github.com/bareridge/grove)): other machines' groves on one board, through the Python client in [`python/`](../python/README.md).
- Anything else that speaks the protocol: [`protocol/v1/`](../protocol/v1/README.md) has its JSON Schema and fixtures.

It used to live in grove-mobile's `bridge/` and then in a repository of its own, so that the bridge, the protocol and its clients are versioned on their own; it is grove's now ([Coming from grove-mobile](#coming-from-grove-mobile), [Coming from the grove-bridge repository](#coming-from-the-grove-bridge-repository)).

## How it fits

```
 phone (grove-mobile)     grove tui on another machine      any client
        │                          │ (grove_bridge_client)       │
        └──────────── wss://<machine>.<tailnet>.ts.net/ws ───────┘
                                    │  tailscale serve: TLS, and who you are
                       grove-bridge (bridge/), one per machine
                         ├── herdr: panes, agents, live screens, typing   (its socket; WSL's through a relay)
                         ├── grove: board, tickets, repos, epics, actions (`grove ... --json`, grove commands)
                         └── extensions: mobile (push notifications, pairing), unless GM_MOBILE=0;
                                         preview (worktrees' dev servers), with GM_PREVIEW=1
```

**grove decides, the bridge relays.** Workflow rules live in grove and reach the bridge as `grove ... --json`; actions run `grove` commands, whose checks and refusals come back as they are. The bridge never re-derives a grove rule, and its clients never do either.

**One bridge per machine, no relay.** A client connects to each machine's bridge directly; a machine that is off takes only its own groves with it. Ids are unique per bridge, so a client keys everything by (bridge address, id).

**The core and its extensions.** `bridge/server.ts` is the core: the Grove host API (sessions and panes, the live pane view, typing, chat, spaces, the board, actions, plugins, epics, tickets and repos, uploads and attachments, updates). Everything only some clients need is an extension (`bridge/extension.ts`): `bridge/mobile/` holds the phone's notifications (Web Push, Firebase Cloud Messaging, the in-app notices) and pairing (the QR code), and nothing in the core imports it. A bridge lists its extensions in its first message (`bridge.extensions`), so a client knows what it may ask.

| Path | What |
| --- | --- |
| `bridge/main.ts` | The daemon's entry point (`bun start`): the core, the mobile extension unless `GM_MOBILE=0`, self-update |
| `bridge/server.ts` | The core: the WebSocket and HTTP endpoints |
| `bridge/extension.ts` | What an extension is: messages and HTTP routes it handles, start / stop / close hooks |
| `bridge/secrets/` | The secrets extension: `broker.ts` (requests, signed approvals, grants, audit), `input.ts` (typed input's seal and fingerprint), `keys.ts`, `op.ts`, `socket.ts`, `passkey.ts` and `web.ts` with `page/` (typing a value at a desktop, approved with a passkey); `vault/` is the sealed vault for remembered secrets, loaded only with `GM_VAULT=on` |
| `bridge/schedules/` | The schedules extension: `index.ts` (the clock that ticks grove's schedules, and the list / runs / approve messages) |
| `bridge/pins/` | The pins extension: shared pins, names and use (`grove pins`); `GM_PINS=off` leaves it out |
| `bridge/preview/` | The preview extension: `index.ts` (the messages), `ports.ts` (a worktree's listening ports, from `/proc`), `proxy.ts` (the preview listener) |
| `bridge/mcp/` | The MCP extension: `index.ts` (Streamable HTTP at `/mcp`), `rpc.ts` (JSON-RPC), `tools.ts`, `events.ts`, `runtime.ts`, `stdio.ts` |
| `bridge/share/` | The share extension: `prompt.ts` (signed prompt links), `links.ts` (watch links and their waiting messages), `page.ts` (the pages it serves), `cli.ts` (`bun run share:prompt`) |
| `bridge/mobile/` | The mobile extension: `notify.ts`, `webpush.ts`, `fcm.ts`, `unifiedpush.ts`, `agent.ts` and `forward.ts` (agent messages), `pairing.ts`, `qr.ts`, `app-release.ts`, `files.ts` (`GET /file`) |
| `bridge/peer.ts` | Who is asking on a local socket (`/proc`) and from which worktree and pane: shared by the secrets socket and the agent-message socket |
| `bridge/herdr*.ts`, `state.ts`, `stream.ts`, `relay.ts`, `wsl-relay.py` | herdr: the client, the session view, the live view, WSL's herdr through a relay |
| `bridge/grove*.ts`, `epic.ts`, `plugins.ts` | grove: boards, actions, epics, plugins |
| `bridge/chat/` | The chat view: Claude Code, agy and OpenCode transcripts |
| `bridge/uploads.ts`, `attachments.ts`, `bigupload.ts` | Files from the phone: `POST /upload`'s folder, `files.upload`'s, in the agent's worktree, and chunked, resumable big uploads (`POST /upload/big`) |
| `bridge/usage.ts`, `usage-prices.ts` | Usage: tokens, cache hits and estimated cost read from those transcripts |
| `docs/bridge-protocol.md` | The protocol, the contract every client is built against |
| `docs/vault.md` | The Grove vault: why OpenBao, the bareridge/openbao fork, how the bridge runs it sealed |
| `protocol/v1/` | Its JSON Schema and fixtures |
| `python/` | `grove_bridge_client`, the Python client |
| `scripts/` | The Windows logon task, the Claude Code status line, a latency probe |

## Run it

You need herdr 0.7 or newer (for `terminal session observe`), [Bun](https://bun.sh), grove, and Tailscale on the machine and on every client.

```sh
grove bridge setup --allow you@example.com   # your Tailscale login; checks Bun and herdr, runs bun install, installs and starts the service
grove bridge pair                            # the QR code and address that add this computer to the phone app
grove bridge status                          # also: logs [-f], restart, uninstall
tailscale serve --bg 7341
```

It runs from grove's own checkout, as a systemd user unit (Linux), a launchd agent (macOS) or a logon scheduled task (Windows). The settings people set live in a `"bridge"` section of grove's `config.json`: `allow` (a list of Tailscale logins), `name`, `port`, `previews`, `inbox`, `vault`, `channel`, `groves` (a list of grove objects, serialized as JSON to `GM_GROVES`); everything else keeps its default. A `GM_*` variable in the environment wins over the file, so `restart` after an edit. The bridge started this way does not update itself: it restarts on the new code when grove's checkout moves (`git pull`, or updating grove). On a machine with a bridge already running another way, `setup` says so and changes nothing.

The manual way, from a clone of this repo:

```sh
git clone https://github.com/bareridge/grove && cd grove   # the bridge is grove's bridge/ folder; bun and its files are at the repo's root
bun install
GM_ALLOW_USERS=you@example.com bun start   # your Tailscale login
tailscale serve --bg 7341
```

The bridge listens on `127.0.0.1:7341` only. `tailscale serve` is the one way in, and the bridge trusts the `Tailscale-User-Login` header it adds; requests without it are refused. Because that header comes from the device, not the page, a browser page is also checked by its `Origin`: only the bridge's own page and the origins in `GM_TRUSTED_ORIGINS` get in. [docs/bridge-protocol.md](../docs/bridge-protocol.md#connecting) has the exact rules.

`bun run dev` runs it at http://127.0.0.1:7341 with no Tailscale check (`GM_ALLOW_LOCAL=1`), restarting on every change.

### Serving the web app

The bridge serves a web app only when told where it is: `GM_WEB_ROOT=/path/to/grove-mobile/web bun start`. Without it, the bridge is the API only (`/ws`, `/upload`, `/healthz`, `/info`), which is all the native app and the Grove TUI need.

### Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_ALLOW_USERS` | anyone on your tailnet | Comma-separated Tailscale logins allowed in |
| `GM_PORT` | `7341` | Port on 127.0.0.1 |
| `GM_HOST` | `127.0.0.1` | Address to listen on. Keep it loopback: `tailscale serve` is the way in |
| `HERDR_SESSION` / `HERDR_SOCKET_PATH` | herdr's default | Which herdr server to use, resolved like herdr does |
| `HERDR_BIN` | `herdr` | Path to the herdr binary |
| `GM_ALLOW_LOCAL` | off | `1` skips the Tailscale check, for testing on this machine at http://127.0.0.1:7341 |
| `GM_GROVE` | `grove` | The grove command, when there is one grove |
| `GM_GROVES` | unset: one grove, `GM_GROVE` | The groves this bridge serves, as JSON: [More than one grove](#more-than-one-grove) |
| `GM_NAME` | the machine's name | What clients call this bridge |
| `GM_TRUSTED_ORIGINS` | none | Comma-separated origins, besides its own, whose pages may use this bridge: other bridges' web apps |
| `GM_WEB_ROOT` | none: the API only | A web app to serve at `/` ([above](#serving-the-web-app)) |
| `GM_SERVE_WEB` | on | `0` doesn't serve `GM_WEB_ROOT` even when set |
| `GM_UPLOAD_DIR` | `~/.cache/grove-mobile/uploads` | Where uploaded files are kept (7 days) |
| `GM_BIG_UPLOAD_MAX` | `1073741824` (1 GiB) | The largest big upload (`POST /upload/big`), in bytes; `0` turns big uploads off |
| `GM_BIG_UPLOAD_TOTAL` | `4294967296` (4 GiB) | All unfinished big uploads together; they are staged in `<GM_UPLOAD_DIR>/.big` and removed a day after their last chunk |
| `GM_BIG_UPLOAD_RESERVE` | `1073741824` (1 GiB) | Free disk space an upload may not use: a start that would leave less is refused |
| `JIRA_SITE`, `JIRA_EMAIL`, `JIRA_API_TOKEN` | unset | Jira's API, for Jira tickets on the Tickets page |
| `GM_UPDATE_CHANNEL` | the checkout's branch: `edge` on `edge`, else `stable` | Which branch the bridge [updates itself](#automatic-updates) from |
| `GM_AUTO_UPDATE`, `GM_UPDATE_MINUTES`, `GM_UPDATE_REQUIRE_CHECKS`, `GM_SUPERVISED` | on, `30`, off, off | [Automatic updates](#automatic-updates) |
| `GM_MANAGED` | off | `1`: run by `grove bridge`, so no self-update (set by `grove bridge run`) |
| `GM_MOBILE` | on | `0` runs the bridge without the mobile extension: no notifications or pairing, nothing of `bridge/mobile/` loaded |
| `GM_PREVIEW` | off | `1` turns on [previews](#previews) of worktrees' dev servers |
| `GM_INBOX` | off | `1` turns on the [inbox](#inbox): files shared from the phone with Taildrop (grove's `config.json`: `"bridge": {"inbox": true}`) |

The mobile extension's own, read only while it is on:

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_PUBLIC_URL` | asked of Tailscale | The https address the pairing QR code holds, for a machine where `tailscale` can't be asked |
| `GM_NOTIFY_DIR` | `~/.cache/grove-mobile/notify` | The bridge's push keys, the subscribed devices and what was last seen |
| `GM_FCM_KEY_FILE` | unset: use the relay | A Firebase service-account key (JSON), so notices reach the native Android app with it closed, sent straight to FCM; wins over the relay |
| `GM_FCM_RELAY_URL` | unset: Bare Ridge's relay | A stateless push relay (Cloudflare Worker) that gets only the opaque token and wake-up data; your own `https` URL, or `off` for no relay (a URL it can't use is logged, and then there is no relay) |
| `GM_NOTIFY_FULL_MINUTES` | `5` | While a device is subscribed and nobody has a client open, a full grove read this often |
| `GM_NOTIFY_LOCAL_SECONDS` | `60` | The same, a quick read for a grove whose herdr the bridge doesn't show; `0` never |
| `GM_PUSH_CONTACT` | this repository's URL | The contact Web Push services are given (a `mailto:` or `https:` URL) |
| `GM_RELEASE_REPO` | `bareridge/grove-mobile` | GitHub repository (`owner/repo`) whose Android releases `/app-release` and `/app-release/apk` proxy via `gh` |
| `GM_UNIFIEDPUSH` | edge channel on, stable off | `on` or `off` turns [UnifiedPush](#notifications) delivery on or off on either channel (not yet tested on a real phone, so the stable channel leaves it off) |
| `GM_LOOPBACK` | `on` on Windows, else off | `on`: agent messages and secret requests are also taken on `127.0.0.1` ports of their own (one each), behind a handshake, for Python on Windows (which has no Unix sockets); the port and a token are in `<socket>.tcp` beside each, readable by this user only (no listener at all if that cannot be made so). `off` turns it off |
| `GM_AGENT_NOTIFY` | on | `off`: no socket for [agent messages](#agent-messages) (the rest of the extension runs as before) |
| `GM_NOTIFY_SOCKET` | `$XDG_RUNTIME_DIR/grove-bridge/notify.sock`, else `GM_NOTIFY_DIR/notify.sock` | The socket agents and scripts send messages on |
| `GM_NOTIFY_FORWARD` | none | Comma-separated linked bridges (`host.tailnet.ts.net`, `wss://host/ws`) every agent message sent here is also forwarded to |

The `GM_` prefix and the `~/.cache/grove-mobile/` folders keep their names from grove-mobile, so a machine that moves its bridge here keeps its settings, its devices' subscriptions and its push keys.

### Windows

The bridge runs on Windows too (checked with herdr 0.9.5 and Bun 1.4.5 on Windows 11). herdr's default socket is `%APPDATA%\herdr\herdr.sock`; herdr actually listens on the named pipe `\\.\pipe\<that path>`, which the bridge connects to itself, so give `HERDR_SOCKET_PATH` the plain path. In PowerShell, set variables before the command: `$env:GM_ALLOW_LOCAL='1'; bun start`.

### Run it at logon on Windows

`scripts/windows/install-bridge-task.ps1` sets up a scheduled task, `grove-bridge`, that starts the bridge when you log on, with no console window:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\install-bridge-task.ps1 -AllowUsers you@example.com -Start
```

**The run copy.** The bridge doesn't run from the checkout you work in: the script clones this repo's origin (on `edge` for the [edge channel](#the-edge-channel)) into `%LOCALAPPDATA%\grove-bridge\run` (`-RunPath` picks another) and the task runs `bun bridge/main.ts` from there. Your own pulls, branches and worktrees never change what your clients are served; the run copy moves only when an update moves it.

It writes `%USERPROFILE%\.grove\grove-bridge.cmd`, the launcher: it sets the bridge's environment and is its supervisor, starting it again 3 seconds after it exits (after an update that changed bridge code, or a crash), so the bridge runs with `GM_SUPERVISED=1`. Your login only goes in that file, never in the repo. Running the script again updates it in place, keeps every setting you don't pass again, and restarts the bridge if it was running. `-Port`, `-Groves '<json>'`, `-TrustedOrigins`, `-Name`, `-AutoUpdate on|off`, `-RequireChecks on|off` and `-Channel stable|edge` write the matching settings; `-Update`, `-Ref <commit or tag>` and `-Rollback` move the run copy; `-Restart` and `-Uninstall` do what they say. `Get-Help .\scripts\windows\install-bridge-task.ps1 -Detailed` lists them all. The log is `%USERPROFILE%\.grove\grove-bridge.log`.

A machine that ran grove-mobile's task (`grove-mobile bridge`) uninstalls that one first (`install-bridge-task.ps1 -Uninstall` from a grove-mobile checkout), then installs this one.

`tailscale serve --bg 7341` only has to be run once: Tailscale keeps it across reboots. It serves the bridge on 443 (`https://<machine>`); if 443 already serves something else, give the bridge its own port instead, `tailscale serve --bg --https=7341 7341` (`https://<machine>:7341`). `grove bridge setup` says which applies.

### First check on a real herdr

Compare one pane's frame size with what herdr shows:

```sh
herdr terminal session observe <pane_id> --cols 100 --rows 30 | head -c 300
```

The first `terminal.frame` line's `width` and `height` should match. To see how long a keystroke takes to reach the live view, point `bun scripts/latency.ts <pane_id>` (`--wsl <pane_id>` for a pane of WSL's own herdr) at a scratch pane sitting at a shell prompt.

### Plan limits in the chat view

Claude Code only hands its plan limits, cost and context to a status line command. `bun scripts/install-statusline.ts` points Claude Code's `statusLine` at `scripts/statusline.ts` (keeping a backup, and chaining any status line you had; `--remove` puts it back), which saves what it is given for the bridge to send as `status` in a Claude chat.

### Plan limits per account

With [several accounts](#accounts-with-their-own-folder), `usage.summary` shows each one's limits where its status line saved them. Claude Code's is the script above (the accounts share your `settings.json`, so one install covers them). agy reports its plan quota only to a [custom status line](https://antigravity.google/docs/cli/statusline): point `statusLine` at `scripts/agy-statusline.ts` in the `settings.json` of each state folder (`~/.gemini/antigravity-cli`, and each account's own), as below. It keeps the quota in `grove-quota.json` in that folder and nothing else of what agy tells it. `stack_with_default` keeps agy's own status line; to keep a custom one of yours instead, pass it as `--chain <base64 of the command>`.

```json
"statusLine": { "type": "command", "command": "bun /path/to/grove/scripts/agy-statusline.ts", "stack_with_default": true }
```

## Accounts with their own folder

An account in grove's `config.json` can keep its agent's state in a folder of its own ([AI subscription accounts](../README.md#ai-subscription-accounts)), where the bridge would not otherwise look. It asks `grove account --json` for those folders, at most every 30 seconds, and searches them for chat transcripts (chat, watch links, the MCP tools) and usage (Claude Code's and agy's). A WSL grove's accounts apply to its own herdr's panes. With no accounts, a grove too old to answer, or a config grove can't read, the bridge looks only where it always did.

## Usage

`usage.summary` answers with what this machine's agents used: tokens (input, output, cache read, cache write), the cache hit rate, an API-equivalent cost, and plan limit windows, for today and the last 7 days (up to 90), by day, agent, model, repo and worktree, and by account for an agent used on more than one. It reads the transcripts the agents already write (Claude Code's JSONL files, OpenCode's database, agy's conversation databases, read-only), and only what changed since the last read: each JSONL file keeps its offset in `GM_USAGE_DIR/usage.json` (an agy database is read again when it changes), so a restart loses nothing.

One bridge answers for its own machine; a client with several bridges adds them up (the Python client's `merge_usage` does). The cost is an estimate at the API's list prices (`bridge/usage-prices.ts`), not a bill: a subscription isn't billed per token. A model with no price is counted in tokens and listed under `unpriced`.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_USAGE_DIR` | `~/.cache/grove-mobile/usage` | Where the counts and read offsets are kept |
| `GM_USAGE_PRICES` | unset | A JSON file of `{"<model id start>": {"input", "output", "cacheRead", "cacheWrite"}}` ($ per million tokens), adding to or replacing the built-in prices |
| `GROVE_DEV_ROOT` | `~/dev` | The folder holding grove's repos, to tell which repo and worktree a transcript's folder is |

## Attachments

`files.upload` saves a file or photo from the phone in the worktree of the agent it is for, so the agent opens it by a path in its own folder: `<worktree>/.grove/attachments/`. The bridge writes `.grove/.gitignore` (`*`) there, so git never sees the files, the worktree's `git status` stays clean, and `grove remove` takes them away with the worktree; nothing else cleans them up. Only a worktree on a grove's board can be written to, at the path grove gives (for a WSL grove, through `wsl.exe`). Up to 10 MB, and only images (PNG, JPEG, GIF, WebP), PDFs and UTF-8 text, told by their bytes, not their name. The message is in [docs/bridge-protocol.md](../docs/bridge-protocol.md#attachments).

`POST /upload` is still there, for any file up to 25 MB (bigger ones go in chunks through `POST /upload/big`, see the protocol doc), kept for 7 days in `GM_UPLOAD_DIR`, outside every worktree.

## More than one grove

One bridge can serve several groves on its machine; the common case is a Windows PC with WSL, each with its own grove. `GM_GROVES` lists them as JSON:

```powershell
$env:GM_GROVES = '[{"id":"windows","name":"Windows"},{"id":"wsl","name":"WSL","wsl":true}]'
```

| Field | What it is |
| --- | --- |
| `id` | Required. Letters, digits, `-` and `_`. Every row and action is keyed by it |
| `name` | What clients call it, unless the grove names itself in its board JSON |
| `command` | How to run it, the program first: `["grove"]` (the default), or `["C:\\tools\\grove.exe"]` |
| `wsl` | Instead of `command`: `true` (or a distro's name) runs WSL's grove from Windows, as `wsl.exe --cd ~ -e bash -lc 'exec grove "$@"' grove ...` |
| `herdr` | Which herdr its workspaces are in. `true`: the bridge's own (the default without `wsl`). `"wsl"`: a herdr server inside its WSL distro (the default with `wsl`), reached through a relay. `false`: none the bridge shows |
| `color` | `#rrggbb` for its badge |

**WSL's own herdr, from a bridge on Windows.** The bridge on Windows can't open WSL's socket (WSL 2 has no Unix socket interop), and starting `wsl.exe` per keystroke takes a quarter to a full second. So the bridge starts `bridge/wsl-relay.py` once, through one long-lived `wsl.exe`, and multiplexes herdr's socket and its observers over the relay's stdin and stdout: a keystroke then takes 1 to 2 ms. It needs `python3` in WSL and herdr on the login shell's PATH. A pane of a grove's own herdr is keyed by its grove (`wsl/w1:p1`), so it never mixes with the bridge's own herdr's `w1:p1`.

**Features light up per grove.** A grove says what it can do in the `grove` object of its board (`features`: trackers, epics, herdr, tasks, serve, handoff) and which contracts it speaks; the bridge passes that on per grove, refuses what a grove can't do with grove's reason, and marks a grove whose board contract it doesn't read as `unsupported`. **Plugins** a grove's pack declares (grove plugin contract 1) are run by the bridge, per grove, with no shell and a timeout. The exact fields are in [docs/bridge-protocol.md](../docs/bridge-protocol.md#the-grove-board).

## Automatic updates

The bridge checks `origin/main` every `GM_UPDATE_MINUTES` (default 30), or `origin/edge` on the [edge channel](#the-edge-channel). With a clean checkout it fast-forwards, runs `bun install --frozen-lockfile` if the lockfile moved, and restarts itself if bridge code changed (it exits instead when `GM_SUPERVISED=1`, for a supervisor that restarts it). It notes the commit it moved from in the checkout's git config (`grove-bridge.previous`), which is what the Windows script's `-Rollback` goes back to. Clients are told the new build (`version`); `update.check` moves it on request.

- **Follow main** (the default): merge, and every bridge is on it within `GM_UPDATE_MINUTES`.
- **Only when asked**: `GM_AUTO_UPDATE=0`. `update.check` (a client's Check for updates) still moves it, and on Windows so does `install-bridge-task.ps1 -Update`.
- **Green only**: `GM_UPDATE_REQUIRE_CHECKS=1`, on top of either: an update moves only to the newest commit whose GitHub checks all passed. It reads them with `gh`, so the machine needs `gh auth login`.

### The edge channel

**integration branch → `edge` (testing) → `main` (release).** A bridge on the `edge` branch, or with `GM_UPDATE_CHANNEL=edge`, updates itself from `origin/edge`; `bridge.channel` says which it follows. A change is merged into `edge` first and tried on real machines; when edge is good, a PR from `edge` into `main` promotes it. A fix that went straight to `main` is merged back into `edge`. The tests run on PRs into either, and on every push to them.

## Notifications

*The mobile extension.* The bridge tells subscribed devices about the moments that need you, with the client closed: an agent waiting on you or finished, a PR of yours approved, sent back, failing checks or merged, a new review request, and what an agent or script tells you itself ([agent messages](#agent-messages)).

- **Only while someone listens.** With no device subscribed (or every one on Quiet) the bridge reads nothing extra. With one, it keeps reading while no client is open: herdr's events (free: it watches them anyway), a full `grove board --json` every `GM_NOTIFY_FULL_MINUTES`, and a quick `--local` read every `GM_NOTIFY_LOCAL_SECONDS` for a grove whose herdr it doesn't show.
- **What changed** is one read of grove's JSON compared with the last: no workflow rule is worked out here. The first read announces nothing. What was seen is kept in `GM_NOTIFY_DIR/memory.json`, so a restart neither repeats old news nor loses what changed while it was down.
- **Web Push** needs no account: the bridge makes its own VAPID key pair the first time a device asks (`GM_NOTIFY_DIR/vapid.json`, readable only by you) and encrypts each message for the one device it's for (RFC 8291).
- **Android push** goes through Firebase Cloud Messaging: by default via a stateless relay (`GM_FCM_RELAY_URL`, no setup; it gets only the app's opaque token and the wake-up data, and a `429` or error keeps the subscription, a `404`/`410` drops it), or direct with your own service-account key (`GM_FCM_KEY_FILE`, which wins; Firebase console, Project settings > Service accounts > Generate new private key). The key is a password: keep it on the bridge's machine, readable only by you, never in a repo. An FCM push carries no words, only which subscription it is for, how many updates and what a tap opens; the app wakes and asks the bridge for the rest over the tailnet (`notices.watch` with `since`). The app side of this (`google-services.json`, building the APK) is in grove-mobile's README.
- **Fewer wake-ups.** A device can ask for routine notices to be grouped (`group`: at most one push in 5 minutes, except for something waiting on you or a `high`/`urgent` agent message), and the app on screen isn't also pushed to (`live`). The protocol doc has the rules.
- **UnifiedPush** is the Firebase-free alternative for the Android app, on the edge channel only for now (it is not yet tested on a real phone): on the stable channel the bridge neither lists it nor accepts a new subscription, unless `GM_UNIFIEDPUSH=on`; `GM_UNIFIEDPUSH=off` turns it off on edge. A subscription made earlier is kept on a bridge that has it off, not sent to, and said once in the log. It needs no key on the bridge: the app registers with a distributor on the phone (ntfy, Sunup, ...) and subscribes the endpoint it gets (`delivery: "unifiedpush"`, target `{endpoint}`). The bridge accepts only `https` endpoints that are not loopback, private or link-local (a Tailscale address, `.local` and `.internal` count as private), and POSTs the same wordless wake-up an FCM push carries; the distributor's server sees only counts and where a tap goes. A `404`/`410` answer drops the subscription.

### Agent messages

Agents and scripts tell you things themselves: `grove notify "Tests pass" "42 of 42" --priority high` (grove's side), which sends one JSON line on the bridge's local socket. The bridge knows the sender's machine, worktree, agent and pane (from `/proc` and herdr, like the secrets socket: only this user's processes get in), and pushes it as a notice of kind `agent` through the same Web Push and FCM subscriptions, switches (a device can turn agent messages off, or mute a worktree) and quiet hours as everything else. A tap opens the sender's chat, or its link.

- **Limits.** A looping agent can't bury the phone: 5 at once per worktree, then one each 30 s; 20 at once for the whole bridge, then one each 6 s. The same message within 10 minutes is told once.
- **History.** The last 200 agent messages of 7 days are kept (`GM_NOTIFY_DIR/messages.json`), so the app's list (`notices.history`) and an app woken by a push show what it missed.
- **Linked machines.** A machine whose phone is subscribed on another bridge lists it in `GM_NOTIFY_FORWARD`; each message sent here is passed on (`notify.forward`, as this machine's Tailscale login, so the other bridge's `GM_ALLOW_USERS` must allow it). A forwarded message is never forwarded again, and a phone that hears it from both shows it once.
- **Windows.** The Python client cannot open a Unix socket there, so the bridge also listens on a loopback port of its own (never the web port, so `tailscale serve` never reaches it). Its port and a token are in `notify.sock.tcp` beside the socket, a file only this user can read (its ACL is cut to this user), and each side proves it knows the token (HMAC over a fresh challenge) before the client sends a request: [the protocol](../docs/bridge-protocol.md#agent-messages). Restart the bridge once after updating to get it.
- **Secrets too.** The secrets socket has its own loopback listener the same way (`secrets.sock.tcp`, its own token), and its clients ask for every answer to be signed with the token, so a secret or an approval is never taken from an unsigned line.
- **Fails alone.** The sender gets its answer when the message is taken, never waits on a push service, and a bridge that can't make the socket says so in its log and runs on.

The socket's lines are in [docs/bridge-protocol.md](../docs/bridge-protocol.md#agent-messages).

**Pairing a phone.** A bridge started with the Tailscale check prints a QR code of its https address in its log (`grove bridge pair`, from any folder, prints it again with the bridge's own settings; in this checkout `bun run pair` does too); the native app scans it to add the bridge.

The messages are in [docs/bridge-protocol.md](../docs/bridge-protocol.md#notifications).

## Secrets

The `secrets` extension lets an agent get an API key or password without it passing through a chat transcript. The agent asks on a local socket with a fresh public key, your paired phone shows the request (machine, worktree, agent, the key's fingerprint) and you type or paste the value there; the phone encrypts it to that key and signs it with its device key, and the bridge hands the ciphertext to the asking process, which alone can open it. The bridge never holds the value. Reading from 1Password through `op` is kept, behind `GM_SECRETS_OP=on` (off by default). The protocol is in [docs/bridge-protocol.md](../docs/bridge-protocol.md#secrets).

Set up, once, on the bridge's machine:

1. Pair a phone: `bun run secrets:pair` prints a one-time code (5 minutes); the phone registers its Ed25519 public key with it (`secrets.register`).
2. *Only for the 1Password source:* make a 1Password **service account** with read access to one vault (`Grove`) and put its token in a file only you can read: `~/.config/grove-bridge/op-service-account-token` (`chmod 600`), or a systemd credential named `op-service-account-token`; install the `op` CLI and set `GM_SECRETS_OP=on`.
3. An agent asks with one JSON line on the socket (default `$XDG_RUNTIME_DIR/grove-bridge/secrets.sock`): `{"op":"ask","name":"TOKEN","reason":"why","pid":<its pid>,"pubkey":"<X25519, base64>"}` (grove's `secret run` does this), or, with `GM_SECRETS_OP=on`, `{"op":"read","ref":"op://Grove/item/field","reason":"why","pid":<its pid>}`.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_SECRETS` | on | `off` is the kill switch: no extension, no socket |
| `GM_SECRETS_OP` | off | `on` turns on the 1Password source (`read`); typed input needs no 1Password |
| `GM_SECRETS_VAULT` | `Grove` | The one vault that can be asked of |
| `GM_SECRETS_DIR` | `~/.config/grove-bridge/secrets` | Paired devices' public keys and `audit.log` (no values) |
| `GM_SECRETS_SOCKET` | see above | The request socket |
| `GM_SECRETS_LINKS` | none | Comma-separated linked peers (`host[:port]`, `https://...` or `wss://.../ws`) whose typed requests this bridge also shows a page for, answered with a passkey registered here. The peer must list this bridge in its `GM_SECRETS_TRUST`; this bridge needs to know its own address (`GM_PUBLIC_URL` or `tailscale serve`). Both are opt-in; unset, nothing changes |
| `GM_SECRETS_TRUST` | none | Comma-separated origins (`https://host[:port]`) of linked bridges whose passkeys this bridge's paired phone may approve, one by one, to answer requests here. See [one passkey for linked machines](../docs/bridge-protocol.md#secrets) |
| `GM_SECRETS_TOKEN_FILE` | see above | The service account's token file |

**Typing at a desktop.** The same request can be answered in a browser instead of on the phone: grove prints a link (`https://<bridge>/secret/<id>`), the page is served by the bridge behind the same Tailscale login, seals the value in the browser to the request's key, and a **passkey** approves it (WebAuthn, user verification required, bound to the bridge's address). Register one with `grove secret pair-browser` (a one-time code, typed on `/secret/pair`); `grove secret passkeys` and `grove secret unpair-browser` list and remove them. The link needs the bridge's address: `GM_PUBLIC_URL`, else `tailscale serve`'s name, else the machine's tailnet name. A passkey approves typed input only. Details are in [the protocol](../docs/bridge-protocol.md#secrets).

**One passkey for linked machines (opt-in on both bridges).** A passkey is bound to one bridge's address, so by default each linked machine needs its own. With `GM_SECRETS_LINKS` on the bridge whose page you use and `GM_SECRETS_TRUST` on the machine whose agent asked, the page shows that machine's request too, and the passkey registered here answers it. The other machine's own phone must approve each passkey once (its card names this bridge and carries a match code), and that machine checks every assertion itself: the forwarding bridge can't change the value, replay an answer or use a passkey the phone never approved. Unset on either side, nothing changes. What a compromised forwarding bridge could still do is in [the protocol](../docs/bridge-protocol.md#secrets).

What this protects against: a secret landing in a transcript, the bridge or its logs, and an agent holding a secret nobody approved. It does not isolate a hostile process running as the same user (it could read the child's environment, or the token file): the socket trusts the machine's user, as the bridge does.

**Remembering a secret** uses a sealed [OpenBao](https://openbao.org) vault on the bridge's machine, unsealed only by a phone approval, for one operation at a time. It is **off** unless you turn it on, and then inert until the phone sets it up; without it nothing of it is loaded. [docs/vault.md](../docs/vault.md) says why OpenBao, where its fork and builds are, and how the bridge runs it; the messages are in [the protocol](../docs/bridge-protocol.md#the-vault). With a passkey and a browser that support WebAuthn PRF, a phone can enable the vault for that passkey once, and then `/secret/vault` remembers and reads secrets with one passkey prompt (opt-in per passkey; [docs/vault.md](../docs/vault.md) has the threat note).

1. Install the binary (the fork's release for this machine, checked against a checksum written in the code): `bun run vault:install`. Works on Linux, macOS and Windows; nothing is downloaded by the bridge itself.
2. Set `GM_VAULT=on` and restart the bridge. `vault.status` now says `installed: true, setup: false`.
3. Set it up from the phone (`vault.request` `setup`): the phone gets the unseal key, sealed to a key it made for it, and keeps it behind its biometrics (and a backup in 1Password). The bridge keeps no copy.

| Variable | Default | |
| --- | --- | --- |
| `GM_VAULT` | off | `on` loads the vault. Nothing else in `GM_VAULT_*` does anything while it is off |
| `GM_VAULT_DIR` | `~/.local/share/grove-bridge/vault` (`%USERPROFILE%\.local\share\...` on Windows) | The vault's folder: owner-only (mode `0700`, an owner-only ACL on Windows). Binary, config, storage, its audit log, the bridge's AppRole, the names index |
| `GM_VAULT_TIMEOUT_SECONDS` | `30` | The longest one operation may take (5 to 300); `bao` is stopped at the deadline |
| `GM_VAULT_VERSION`, `GM_VAULT_SHA256` | the pinned release | For `vault:install` only: another release of the fork, with its package's SHA-256 |

Whatever the vault does (missing, corrupt, crashed, hung), the bridge, the board, notifications and typed secret input without storage carry on; only the request that wanted it gets an error.

## Schedules

The `schedules` extension runs [grove's schedules](https://github.com/bareridge/grove) (`grove schedule`) on the machine that is always on: a nightly prompt, a review started when one is requested of you, a recipe that stops to ask you. grove decides everything (what is due, what a trigger means, what a step does); the bridge keeps the clock. Every `GM_SCHEDULES_SECONDS` it runs `grove schedule tick` in each grove, which fires what is due, asks GitHub about the triggers (issues, PRs, checks) and advances the runs, with no terminal open. A run that waits for your answer is told to paired phones like an agent that waits (`approval requested`), and the phone answers it (`schedules.approve`). The messages are in [docs/bridge-protocol.md](../docs/bridge-protocol.md#schedules).

It fails safe: a grove without `grove schedule` is asked again only every 30 minutes and says so in `schedules.list`; a grove with no schedules costs one `grove schedule list` per interval; a grove that already runs its own `grove schedule tick --watch` is left to it, so nothing fires twice.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_SCHEDULES` | on | `off` is the kill switch: no extension, nothing ticks |
| `GM_SCHEDULES_SECONDS` | `120` | Seconds between looks (at least 15): also how often triggers are asked of GitHub |

## Failover

Not an extension, no messages: a timer in `bridge/failover.ts`. Every `GM_FAILOVER_SECONDS` it asks each grove `grove failover --status --json` and, when that grove's `config.json` has `"failover"` and nothing else is sweeping, runs `grove failover` (one sweep). grove decides everything and takes its own lock, so a `grove failover --watch` on the same machine never runs at the same time. A grove without `"failover"` costs one status read per interval. What holds when the bridge restarts (every update does one): **on Linux with systemd**, a restart kills every process in the bridge's unit (`KillMode=control-group`), so a sweep is started in a scope of its own (`systemd-run --user --scope`, used when it answers on this machine) and finishes (its output goes to the bridge through a pipe, and a sweep whose pipe has closed goes quiet and carries on); this does not depend on the unit file, so an existing install needs no change. **Without systemd, on Windows and on macOS**, a sweep is a plain child process of the bridge: it is not stopped by the bridge's own code, but whether it survives the bridge's end depends on how the bridge is supervised there, and nothing here promises it. A sweep cut short is not lost: `failover.json` says what was under way, and grove's next sweep settles it from the panes, and, when no agent of any kind runs there and the move's handoff is under an hour old, starts the agent it was moving to, once (else one notice). A sweep that runs longer than an hour is stopped.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_FAILOVER` | on | `off` is the kill switch: nothing is swept by this bridge |
| `GM_FAILOVER_SECONDS` | `60` | Seconds between sweeps (at least 15) |

## Turn diffs

The `diff` extension answers `diff.get` with what an agent's turn changed in its worktree, for review on the phone: a bounded unified diff per file, against the state when the turn began or against the repo's default branch. It notes a git tree of the worktree (a throwaway index; the repo's own index, refs and files are never touched) when a pane's agent starts working, and only ever reads the worktree of a pane on a grove's board. The messages are in [docs/bridge-protocol.md](../docs/bridge-protocol.md#turn-diffs).

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_DIFF` | on | `off` is the kill switch: no extension, no notes, `diff.get` is unknown |

## Watchers

The `watchers` extension runs 24/7 monitors (`github_pr`, `github_workflow`, `github_branch`, `http_ping`) on the bridge's machine and delivers state-change alerts through the mobile notifier (or `grove notify` from the CLI). It also ships a grove plugin (contract 1) so the phone can view monitor status and run `sub` / `unsub` / `list` / `check` / `add` / `remove` / `command`.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_WATCHERS` | on | `off` is the kill switch: no extension, nothing ticks |
| `GM_WATCHERS_DIR` | `~/.config/grove-bridge/watchers` | Folder holding `monitors.json` and `state.json` |
| `GM_WATCHERS_FILE` | `$GM_WATCHERS_DIR/monitors.json` | Path to the monitors file |
| `GM_WATCHERS_STATE` | `$GM_WATCHERS_DIR/state.json` | Path to the persisted watcher state |
| `GM_WATCHERS_SECONDS` | `900` | Seconds between checks (at least 30) |

Example `monitors.json`:

```json
[
  { "id": "api-pr42", "name": "API Fix PR #42", "type": "github_pr", "repo": "acme/app", "pr": 42, "enabled": true },
  { "id": "ci-main", "type": "github_workflow", "repo": "acme/app", "workflow": "ci.yml", "branch": "main", "enabled": true },
  { "id": "release-branch", "type": "github_branch", "repo": "acme/app", "branch": "release", "enabled": true },
  { "id": "health", "type": "http_ping", "url": "https://status.example.test/health", "expected_status": 200, "enabled": true }
]
```

To expose the watchers panel and `sub` / `unsub` / `list` actions in a grove pack's `pack.json`:

```json
{
  "plugins": [
    { "id": "watchers", "name": "Watchers", "command": ["bun", "/path/to/grove/bridge/watchers/cli.ts"], "contract": 1 }
  ]
}
```

## Inbox

Files shared from the phone to this machine with Taildrop (the Android share sheet's Tailscale target), received into `~/.grove/inbox/` and offered to a client, which lets the user pick the agent a file is for. Off unless `GM_INBOX=1`: Taildrop has one inbox per machine, and turning this on takes it over (`tailscale file get --wait` runs from the bridge, round after round); turning it off gives it back, and what was not yet fetched is still in Tailscale's inbox. Needs the user to be the Tailscale operator (`sudo tailscale set --operator=$USER`, once). Linux first; where Tailscale's command line can't do it, the extension says so in its `state`.

A file that arrives is data from outside: it is named safely, kept `0600`, never opened or run, and reaches an agent only when the user picks a worktree for it (`inbox.assign`, which copies it as an attachment). The protocol, limits, and what happens with a full disk, two bridges, a file still arriving or the bridge off, are in [the protocol](../docs/bridge-protocol.md#inbox). Settings: `GM_INBOX_DIR`, `GM_INBOX_MAX_FILE_MB` (100), `GM_INBOX_MAX_MB` (1000), `GM_INBOX_MIN_FREE_MB` (500), `GM_INBOX_DAYS` (14), `GM_INBOX_TAILSCALE` (the command, for tests). Code: `bridge/inbox/` (`receiver.ts` receives and keeps, `index.ts` is the messages); tests use a fake `tailscale` and never touch a real inbox.

## Previews

The `preview` extension lets you look at a worktree's dev server from the phone. An agent runs `npm run dev` in its worktree; the bridge finds the ports that worktree's processes listen on (from Linux's `/proc`) and proxies the one you pick, HTTP and websockets, so Vite's hot reload works on the phone too. It is **off unless the machine turns it on**, and reaches no further than the tailnet. The protocol is in [docs/bridge-protocol.md](../docs/bridge-protocol.md#previews).

Turn it on, once, on the bridge's machine:

```sh
GM_PREVIEW=1 bun start                                    # with your other settings
tailscale serve --bg --https=8443 http://127.0.0.1:7342   # the preview listener, on the tailnet
```

The page runs on its own origin (`https://<machine>.<tailnet>.ts.net:8443`), not the bridge's: a dev server's page is code the bridge didn't write, and on the bridge's origin it could talk to `/ws` as you. Every request needs your Tailscale login, as the bridge does. Never `tailscale funnel` that port, and never put its origin in `GM_TRUSTED_ORIGINS`. A browser shows one preview at a time; opening another switches it. A dev server that checks the `Host` header (Vite does) sees its own address, so it needs no `allowedHosts` or `--host` setting.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_PREVIEW` | off | `1` turns previews on: the extension, its messages and its listener |
| `GM_PREVIEW_PORT` | `7342` | The preview listener's port on 127.0.0.1 |
| `GM_PREVIEW_HTTPS_PORT` | `8443` | The https port `tailscale serve` gives it, which clients are told |
| `GM_PREVIEW_URL` | unset | The listener's address as clients reach it (`https://<machine>.<tailnet>.ts.net:8443`), sent whole in each link; without it a client puts the link together from the bridge's host |

## MCP

The `mcp` extension makes the bridge a [Model Context Protocol](https://modelcontextprotocol.io) server, so any agent (Claude Code, OpenCode, ChatGPT, any MCP client) can read grove's board and, if you let it, drive it, without a shell. The protocol is in [docs/bridge-protocol.md](../docs/bridge-protocol.md#mcp).

Add it to an agent on another machine (the bridge must be reachable over Tailscale, `tailscale serve --bg 7341`). **The permission level is chosen in the URL you add:** `/mcp` is read only, `/mcp?access=act` may also start work, prompt agents, answer their questions, finish and nudge. Nothing removes a worktree or forces anything.

```sh
# read only: the board, worktrees, transcripts, tickets, epics, usage, events
claude mcp add --transport http grove https://<machine>.<tailnet>.ts.net/mcp
# and act
claude mcp add --transport http grove-act "https://<machine>.<tailnet>.ts.net/mcp?access=act"
```

For a client on the bridge's own machine, a stdio server needs no bridge, port or Tailscale: `claude mcp add grove -- bun /path/to/grove-bridge/bridge/mcp/stdio.ts` (add `--act` after the path to let it act).

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_MCP` | on | `off` is the kill switch: no extension, `/mcp` is a 404 |
| `GM_MCP_ACCESS` | `act` | `read` makes every connection read-only, whatever its URL asks (and a stdio server's default, with `act`) |

`grove_events` (with `since` and `wait_seconds`) tells what happened: an agent waiting or finished, a PR changed, a secret requested (never its value); the same events are sent as MCP notifications to a client that listens.

## Share links

The `share` extension makes links to hand out. The messages are in [docs/bridge-protocol.md](../docs/bridge-protocol.md#share-links).

**Prompt links.** A ready-made prompt for a repo or a worktree, in a link that opens Grove Mobile with it as a draft: for a PR comment to come back to, or for someone else to start from. The bridge signs it with a key only it holds, so the app shows a draft only from a link this bridge made, unchanged; opening one never sends anything. Make one from the app (`share.prompt.create`) or, on the bridge's machine, from a shell (as the user the bridge runs as):

```sh
bun run share:prompt -- --repo demo --folder quick-Thing "Rebase on main and run the tests."
```

It prints the https form (`https://<machine>.<tailnet>.ts.net/share/prompt?...`, a page that checks the link and opens the app) and the app's own (`grove-mobile://prompt?...`).

**Watch links.** A link to one worktree's chat, for someone on your tailnet who isn't one of `GM_ALLOW_USERS`: they see the agent's conversation live in a browser, read-only, and anything they write waits for you to approve it in the app before it reaches the agent. A link lasts 5 minutes to 24 hours (an hour by default), can be limited to one Tailscale login, and stops working the moment you revoke it. They are **off by default**: `GM_SHARE_WATCH=on` turns them on. Only the link's paths (`/share/watch...`) let such a login in, and only with a valid token; everything else of the bridge stays closed to them. What the agent's chat shows, tool output included, is what they see: share a worktree whose transcript you'd show them.

| Variable | Default | What it does |
| --- | --- | --- |
| `GM_SHARE` | on | `off` is the kill switch: no extension, no links of either kind |
| `GM_SHARE_WATCH` | off | `on` allows watch links |
| `GM_REVIEW_WEBHOOK_SECRET` | unset | the review bot's GitHub App webhook secret: turns on `POST /review/webhook` (the Run full review button), the one path served with no tailnet login and guarded by the signature alone; expose only that path (`tailscale funnel --set-path`) |
| `GM_SHARE_DIR` | `~/.config/grove-bridge/share` | The prompt key (`prompt.key`) and the watch links (`watch-links.json`, token hashes only) |
| `GM_PUBLIC_URL` | the address the client came in on | The https address put in links |

## Feedback from the app

The app can send a report about grove or itself, with screenshots, as a public GitHub issue: the bridge relays it to [`grove feedback`](../README.md#grove-feedback), which files it with your own `gh` login (messages: [Feedback](../docs/bridge-protocol.md#feedback)). The app can only name pictures it uploaded to this bridge, and only grove's or the app's repository. On by default; `GM_FEEDBACK=off` leaves the extension out.

## The protocol

[docs/bridge-protocol.md](../docs/bridge-protocol.md) is Bridge Protocol v1, the contract: every WebSocket message and HTTP endpoint, and the rules that let the bridge and its clients change independently (unknown is ignored, changes are additive, `bridge.protocol` goes up only for a break). [protocol/v1/](../protocol/v1/README.md) is the same in JSON Schema, with fixtures. A change to the bridge's messages updates both in the same PR: `test/protocol.test.ts` fails when the code and the doc disagree, and `test/schema.test.ts` when the schema, the fixtures, the doc's examples or what a live bridge sends disagree.

## The Python client

[`python/`](../python/README.md) is `grove_bridge_client`: asyncio and `websockets`, Python 3.9 or newer. It connects to a bridge, checks it speaks v1, keeps its board, panes and groves current, streams pane output, types into panes and runs grove actions; `BridgeLink` keeps a bridge connected with backoff and a status. Install it from a release tag:

```sh
uv add "grove-bridge-client @ git+https://github.com/bareridge/grove@v1.2.0#subdirectory=python"
```

## Develop

```sh
bun install
bun test                 # the bridge, its protocol doc, schema and fixtures
bun run typecheck
cd python && uv run pytest   # the Python client, including a session with the real bridge
```

Test data is made up, in the real shape (`test/*-fixture.ts`, `protocol/v1/fixtures/`). `test/fake-herdr.ts` is a herdr server for tests; `bun test/serve-fake-bridge.ts` runs a real bridge over it, for clients in other languages to test against. CI (`.github/workflows/test.yml`) runs all of it on every PR, and `bun test` on Windows too.

**Keep it generic.** No company names, ticket keys, people, machine names, tailnet addresses or real data in code, tests, fixtures, commits or PRs. Personal values are settings, never defaults.

## Releases

Grove and its bridge are one version and one release; see [Releases in the main README](../README.md#releases). The Python client install line pins a tag of it: `grove-bridge-client @ git+https://github.com/bareridge/grove@vX.Y.Z#subdirectory=python`.

Downstream repos pin a tag, and move it in a PR of their own.

## Coming from grove-mobile

The bridge was grove-mobile's `bridge/` until it moved out; issue and PR references in older notes point back at grove-mobile.

- **Run it from here:** `bun start` is now `bun bridge/main.ts` (it was `bun bridge/server.ts`, which is now the core only and starts nothing by itself).
- **The web app is served only with `GM_WEB_ROOT`** pointing at grove-mobile's `web/`.
- **Settings and data stay where they were:** every `GM_` variable, `~/.cache/grove-mobile/` (uploads, notify, status). The self-update's rollback key is now `grove-bridge.previous`, and the Windows task is `grove-bridge`.
- **The protocol is the same v1,** plus `bridge.extensions`. A client that doesn't know the field keeps working.

## Coming from the grove-bridge repository

The bridge now lives in this repository, and the old grove-bridge repository (private) is no longer where it is updated. Its history did not come over, so a checkout of it cannot move to this one with `git pull`: the self-update stops at "not a fast-forward" and the bridge keeps running what it has.

1. Clone this repository next to the old checkout: `git clone https://github.com/bareridge/grove`, then `bun install` in it.
2. Stop the old bridge, and start this one the way you started that one (`bun start`, your service or the Windows task: re-run `scripts/windows/install-bridge-task.ps1` from the new clone, which replaces the `grove-bridge` task).
3. Nothing else changes: the command is still `bun bridge/main.ts`, every `GM_` variable, the folders (`~/.cache/grove-mobile/`, `~/.config/grove-bridge/`, the vault folder), your paired devices, push subscriptions and secrets all stay where they are, and the protocol is the same, so phones and linked machines reconnect on their own.
4. The Python client installs from here now: `grove-bridge-client @ git+https://github.com/bareridge/grove@vX.Y.Z#subdirectory=python`.
