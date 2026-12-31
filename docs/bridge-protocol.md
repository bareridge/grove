# Bridge Protocol v1

Everything a client shows and does goes through the bridge: one WebSocket for live state and commands, and a few HTTP endpoints. This is that protocol, written down as the contract a client is built against. Its clients: Grove Mobile's web app (`web/app.js`, `web/chat.js`, `web/epic.js`, and `web/bridges.js` for several bridges, in [bareridge/grove-mobile](https://github.com/bareridge/grove-mobile)) and its native Android app, and the Grove TUI's linked machines through the Python client in this repo ([`python/`](../python/README.md)).

It is a contract like grove's JSON: the bridge and its clients change independently as long as both keep it. **A change to the bridge's messages updates this file in the same PR.** `test/protocol.test.ts` fails when a message, grove action or HTTP path in the bridge's code isn't documented here, or when this file documents one the code no longer has.

**Machine-readable too.** [`protocol/v1/`](../protocol/v1/README.md) has a JSON Schema for every message in each direction and for `GET /info`, and fixtures: example messages that must validate (`valid/`) and ones that must not (`invalid/`). A client in any language checks itself against those; `test/schema.test.ts` keeps them in step with this file and with what the bridge really sends.

Where this file and the code disagree, the code is right and this file has a bug.

Contents: [Connecting](#connecting) · [Messages](#messages) · [The bridge itself](#the-bridge-itself) · [Sessions and panes](#sessions-and-panes) · [The live pane view](#the-live-pane-view) · [Keys and text](#keys-and-text) · [Attachments](#attachments) · [Chat](#chat) · [Spaces](#spaces) · [The Grove board](#the-grove-board) · [Grove actions](#grove-actions) · [Epics](#epics) · [Tickets and repos](#tickets-and-repos) · [Inbox](#inbox) · [Notifications](#notifications) · [Secrets](#secrets) · [The vault](#the-vault) · [Schedules](#schedules) · [MCP](#mcp) · [Share links](#share-links) · [Updates](#updates) · [Replies and errors](#replies-and-errors) · [HTTP endpoints](#http-endpoints) · [Versioning](#versioning) · [Errors and edge cases](#errors-and-edge-cases) · [Building a client](#building-a-client)

## Connecting

**One bridge per machine.** It listens on `127.0.0.1:7341` only (`GM_PORT` changes the port), and `tailscale serve --bg 7341` puts it on the tailnet with a real certificate:

| What | URL |
| --- | --- |
| The bridge | `https://<machine>.<tailnet>.ts.net` |
| WebSocket | `wss://<machine>.<tailnet>.ts.net/ws` |
| Local development (`GM_ALLOW_LOCAL=1`) | `http://127.0.0.1:7341`, `ws://127.0.0.1:7341/ws` |

A client uses HTTPS and WSS only; plain HTTP exists only for development on the bridge's own machine.

**Authentication is Tailscale's.** `tailscale serve` adds a `Tailscale-User-Login` header (the login of the person whose device made the request) to every request it forwards, and the bridge trusts it because only `tailscale serve` can reach the loopback port. There are no passwords, tokens or cookies; a client sends nothing extra. Every request, the WebSocket upgrade and every HTTP path included, is checked:

| Request | Answer |
| --- | --- |
| No `Tailscale-User-Login` header (not through `tailscale serve`, or a device with no user login) | `401`, body `Open this through tailscale serve` |
| A login not in `GM_ALLOW_USERS` (comma-separated, compared lowercased), when that is set | `403`, body `Forbidden` |
| `GM_ALLOW_USERS` unset | any login on the tailnet is let in |
| The bridge runs with `GM_ALLOW_LOCAL=1` | no check at all; the user is `local` |
| A login not in `GM_ALLOW_USERS`, on a [watch link](#share-links)'s paths (`/share/watch...`) while the `share` extension serves them | let through to that path only; the link's own token decides. Every other path is still `403` |

A refused WebSocket upgrade is a plain HTTP response, so a client sees the upgrade fail with that status.

**The Origin rule.** The login header comes from the device, not from the page, so any page the phone's browser opens, on any site, could otherwise open a WebSocket to the bridge and have it added (cross-site WebSocket hijacking). Browsers always send `Origin` on a WebSocket upgrade and a cross-origin POST, and a page can't change it. So every request, after the login check, is accepted only when its `Origin` is:

| `Origin` | Answer |
| --- | --- |
| absent | accepted: not a browser page. A native client sends none and needs nothing more; the login rule above still decides |
| the bridge's own: its host is the request's `Host`, and the request came through `tailscale serve` (its login header present) or on a loopback address | accepted |
| listed in `GM_TRUSTED_ORIGINS` (comma-separated origins, compared exactly: scheme, host and port; a bare host there means `https://`) | accepted: another bridge's web app, talking to this one |
| anything else, `null` included | `403`, body `This page's origin isn't trusted by this bridge (GM_TRUSTED_ORIGINS)` |

"Through `tailscale serve` or on loopback" is what makes the bridge's own origin its own: a page on a DNS name rebound to the bridge's address sends matching `Host` and `Origin`, but neither the certificate `tailscale serve` proves nor a loopback address.

**Several bridges.** A bridge is a machine, serving the groves on it. A client that talks to several connects to each directly (no bridge relays another) and keys each by the address it connects to. Every id a bridge sends is unique within that bridge (a grove's `id`; a row's `id`, which starts with its grove's; a pane's `pane_id`, `workspace_id` and `tab_id`; the `grove` and `herdr` a pane names), and two bridges can send the same ones (each has a grove `local` and a pane `w1:p1`), so **(bridge address, id)** is what is unique everywhere. Messages to a bridge use that bridge's own ids. A browser client served by one bridge needs its origin in each other bridge's `GM_TRUSTED_ORIGINS`; a native client needs nothing.

## Messages

Every WebSocket message is one JSON object in a text frame, with its type in `t`. The bridge accepts `permessage-deflate`: with a client that offers it, messages of 1 KB and more are sent compressed (a client that doesn't is sent them as they are). Below, each message's heading says which way it goes: **(to the bridge)** from the app, **(from the bridge)** to it. Fields are required unless marked optional (`?`). Types are TypeScript's: `string`, `number`, `boolean`, `T[]`, `A | B`, `null`.

The first message on every connection is [`bridge`](#bridge-from-the-bridge), then `session`.

The bridge keeps nothing about a client between connections: what a connection watches (a pane, a chat, the board) ends when it closes, and a client asks again after reconnecting. Each connection watches at most one pane, one chat and one board subscription at a time; asking again replaces the earlier one.

A request that changes something carries an `id` (any JSON value; the web app uses numbers or strings), echoed in its reply so the client can match them. Reads that answer with their own message (`tickets.list`, `epic.get`, ...) don't echo it.

## The bridge itself

### `bridge` (from the bridge)

Who the bridge is and how it is. Always the **first message** on a new connection; sent again in answer to `bridge.get`. `GET /info` returns the same `bridge` object over HTTP.

| Field | Type | Meaning |
| --- | --- | --- |
| `bridge.protocol` | `number` | The protocol version this bridge speaks: `1`. A bridge whose first message isn't `bridge` is older than 1 (see [Versioning](#versioning)) |
| `bridge.name` | `string` | What to call it: `GM_NAME`, else the machine's name |
| `bridge.machine` | `string` | The machine's own name |
| `bridge.version` | `string` | The grove-bridge build it runs (a commit), as `session`'s `version` |
| `bridge.channel` | `"stable" \| "edge"` | The update channel it follows: `stable` is `main`, `edge` the `edge` branch ([README](../README.md#the-edge-channel)). An older bridge doesn't send it: stable |
| `bridge.herdr` | `{connected: boolean, version: string, error: string}` | Its own herdr: answering now, herdr's version, and why not (`""` when it answers) |
| `bridge.groves` | `GroveInfo[]` | Every grove it serves, as `grove`'s `groves` ([GroveInfo](#grove-from-the-bridge)) |
| `bridge.extensions` | `string[]` | The [extensions](#extensions) it runs, like `"mobile"`. A client sends an extension's messages only to a bridge that lists it. A bridge from before extensions doesn't send it: treat it as `["mobile"]` |
| `bridge.bigUploads` | `{max: number, chunk: number}?` | Present when the bridge takes [big uploads](#post-uploadbig): `max` the largest file in bytes, `chunk` the most bytes one chunk may carry. Absent: it doesn't, and `POST /upload` (25 MB) is the way |

A grove's board is read only while some connection watches the board (`grove.watch`), so a grove can say `read: false` here before that; the `grove` messages that follow carry the same `GroveInfo`s, kept current. A client showing several bridges' health keeps each one's `bridge`, and marks a bridge offline (with when it last heard from it) while its connection is down.

```json
{"t":"bridge","bridge":{"protocol":1,"name":"Lab","machine":"LAB-PC","version":"a1b2c3d","channel":"stable","herdr":{"connected":true,"version":"0.9.5","error":""},
 "groves":[{"id":"local","name":"Box","color":"","herdr":true,"herdrError":"","error":"","read":true,"unsupported":false,"features":{},"version":"1.0.0","contracts":{"board":1,"epic":1,"info":1}}],"extensions":["mobile"]}}
```

### `bridge.get` (to the bridge)

No fields. The bridge answers with `bridge`.

## Sessions and panes

herdr runs the terminals; the bridge keeps a view of herdr's session (its workspaces, tabs and panes) and sends it whole whenever it changes.

**More than one herdr.** A bridge always reads its own herdr. A grove with a herdr of its own (WSL's grove on a Windows PC, `GM_GROVES`' `herdr: "wsl"`) adds that herdr's panes too, through a relay. Two herdr servers number their panes independently (both can have a `w1:p1`), so every pane, workspace and tab id in `session` is a **key**:
- a pane of the bridge's own herdr keeps herdr's id: `w1:p1`, workspace `w1`;
- a pane of a grove's own herdr is `<grove>/<herdr's id>`: `wsl/w1:p1`, workspace `wsl/w1`, tab `wsl/w1:t1`. herdr's ids never contain `/`.

Treat keys as opaque and send them back exactly as `session` gave them: every message that names a pane or space (`watch`, `send`, `keys`, `choose`, `chat`, `commands`, `space.rename`, `space.close`) goes to the herdr its key names. With one grove and one herdr, ids are herdr's own and nothing below about several herdrs appears.

### `session` (from the bridge)

The session view. Sent first on every new connection, again each time herdr's session changes (on herdr's events, and a 5 s poll as a backstop; only when something changed), and as the answer to `refresh`.

| Field | Type | Meaning |
| --- | --- | --- |
| `view` | `SessionView` | herdr's session, below |
| `version` | `string?` | The bridge's build (see [Versioning](#versioning)). On the first message and on `refresh`'s answer; not on change pushes |

`SessionView`:

| Field | Type | Meaning |
| --- | --- | --- |
| `connected` | `boolean` | The bridge's own herdr answered the last snapshot |
| `error` | `string?` | Why not, when `connected` is false |
| `version` | `string?` | The bridge's own herdr's version |
| `panes` | `PaneView[]` | Every pane of every herdr. With the bridge's own herdr gone, its last known panes; a grove's own herdr that can't be reached has none here |
| `herdrs` | `HerdrStatus[]?` | Every herdr the bridge reads. Only when it reads more than its own, or serves more than one grove |

`PaneView`, sorted agents first, then by status (blocked, done, working, idle, unknown), workspace, pane id:

| Field | Type | Meaning |
| --- | --- | --- |
| `pane_id` | `string` | The pane's key, like `w1:p2` or `wsl/w1:p2`: what every pane message names |
| `workspace_id` | `string` | Its workspace's key, like `w1` or `wsl/w1`. A board row's `workspace` matches it |
| `tab_id` | `string` | Its tab's key |
| `workspace` | `string` | The workspace's label |
| `tab` | `string` | The tab's label |
| `name` | `string` | The pane's label, else its agent, else its title, else its id |
| `agent` | `string?` | The agent's display name, when an agent runs in it. Absent: a plain terminal |
| `agent_id` | `string?` | herdr's agent id, like `claude` or `agy` |
| `status` | `"blocked" \| "done" \| "working" \| "idle" \| "unknown"` | The agent's state. `blocked`: it waits for you |
| `title` | `string?` | The terminal's title |
| `cwd` | `string?` | The foreground process's folder |
| `cols`, `rows` | `number?` | The pane's size on the desktop |
| `session` | `{source, agent, kind: "id" \| "path", value}?` | The agent's own session (a Claude session id, an agy conversation), as herdr's integration reports it; an agy subagent's conversation is replaced by the top-level one that started it |
| `chat` | `boolean?` | The bridge can show this pane as a chat (Claude Code, agy and OpenCode today) |
| `herdr` | `string?` | The herdr it is in: `""` for the bridge's own, else the grove whose own herdr it is. Present whenever `herdrs` is |
| `grove` | `string?` | The grove it belongs to, for its badge. A grove's own herdr's panes always have it; the bridge's own herdr's panes have it when exactly one grove uses that herdr |

`HerdrStatus`: `id: string` (as in a pane's `herdr`: `""` for the bridge's own), `grove: string` (the grove its panes belong to, `""` when several groves share it), `connected: boolean`, `error?: string`, `version?: string`.

```json
{"t":"session","version":"ab0c87f","view":{"connected":true,"version":"0.9.5","panes":[
  {"pane_id":"w1:p1","workspace_id":"w1","tab_id":"w1:t1","workspace":"quick-Example","tab":"1",
   "name":"Claude","agent":"Claude","agent_id":"claude","status":"blocked","cwd":"/home/me/dev/app/quick-Example",
   "cols":120,"rows":40,"session":{"source":"herdr","agent":"claude","kind":"id","value":"0f3c…"},"chat":true}]}}
```

### `refresh` (to the bridge)

Reads every herdr now. Answered with `session` (with `version`). No fields.

A grove [helper](../README.md#grove-helper)'s pane (in a tab labelled `helper-<leader>.<name>`) is left out of `panes` while it works or is idle: it reports to its task's agent, not to the user. One waiting at a prompt (`blocked`) is listed, since only the user can answer it. A left-out helper's pane can still be opened by the key its task's board row gives (`helpers[].pane`).

## The live pane view

A pane's screen, streamed from `herdr terminal session observe`. Observing is read-only: it never resizes the desktop's pane or types into it.

### `watch` (to the bridge)

Starts streaming a pane, replacing any pane this connection watched before.

| Field | Type | Meaning |
| --- | --- | --- |
| `pane` | `string` | The pane id |
| `cols` | `number?` | Columns to render at. Default the pane's own; 2 to 400 (out of range or not a number: 80) |
| `rows` | `number?` | Rows. Default the pane's own; 2 to 200 (else 24) |

Answered with `frame`s, until `closed`. A pane not in the session is answered with `closed` at once (`reason: "no such pane"`).

### `unwatch` (to the bridge)

Stops the stream. No fields, no answer.

### `frame` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `pane` | `string` | The pane |
| `full` | `boolean` | A whole screen: reset the terminal before writing it. Otherwise a change to apply on top |
| `width`, `height` | `number` | The frame's size in cells; resize the terminal when it changes |
| `bytes` | `string` | Base64 of the ANSI bytes to write to a terminal emulator |

herdr sends a frame only when the screen changes, so an idle pane is silent.

```json
{"t":"frame","pane":"w1:p1","full":true,"width":100,"height":30,"bytes":"G1tIG1sySi4uLg=="}
```

### `closed` (from the bridge)

The stream ended. `pane: string`, `reason: string`: `no such pane`, `invalid pane id`, `closed`, herdr's own reason, or the observer's error output. Not sent after `unwatch` or a new `watch`.

## Keys and text

These type into a pane through herdr's API. The pane must be in the current session view, or the answer is `error` with `no such pane`. Each is answered with `ok` or `error` carrying its `id`.

### `send` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in the answer |
| `pane` | `string` | The pane |
| `text` | `string?` | Text to type, at most 65,536 characters (`text too long`) |
| `submit` | `boolean?` | Press Enter after it |
| `clear` | `boolean?` | First empty the agent's input box (12 rounds of Ctrl+U and Backspace), so a slash command isn't appended to a half-written draft |
| `once` | `string?` | A key unique to this text, up to 128 characters. The bridge types a pane's text at most once per key (it remembers keys for 24 hours, until it restarts): sent again with the same key, from this connection or another, it is answered `ok` with `duplicate: true` and not typed. For a client that resends after a dropped connection without knowing whether the first one arrived. A bridge older than this ignores it |

To attach files, save them first and put `@<path>` for each in `text`: into the agent's worktree with [`files.upload`](#attachments) (the bridge's choice for an agent's pane), or into the bridge's upload folder with [`POST /upload`](#post-upload), as the web app does.

```json
{"t":"send","id":7,"pane":"w1:p1","text":"Run the tests @/home/me/.cache/grove-mobile/uploads/20261128093000-1a2b-log.txt","submit":true,"clear":true}
```

### `keys` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `pane` | `string` | The pane |
| `keys` | `string[]` | 1 to 32 keys, pressed in order |

A key is `[ctrl+|alt+|shift+]...` then one of: a lowercase letter or a digit, `enter`, `esc`, `tab`, `up`, `down`, `left`, `right`, `backspace`, `delete`, `pageup`, `pagedown`, `home`, `end`, `space`, or `f` and one or two digits (`f1`, `f12`). Lowercase. Anything else: `error` with `unsupported key`.

```json
{"t":"keys","id":8,"pane":"w1:p1","keys":["shift+tab"]}
```

**Typing lands in order.** A connection's `send`, `keys` and `choose` are run one after another, in the order they arrived: each waits for the one before to reach the pane. So a client can type key by key (a message per keystroke, as the native app's direct input does) without waiting for each `ok`. Other messages don't wait behind typing.

## Attachments

A file or photo for an agent, saved in the worktree it works in, so the agent opens it by a path in its own folder. It goes in `<worktree>/.grove/attachments/`, a folder that hides itself from git (the bridge writes `.grove/.gitignore`, `*`, when there is none): the worktree's `git status` stays clean, and `grove remove` takes the files away with the worktree. Only a worktree on a grove's board can be written to, at the `path` grove gives it (for a WSL grove, inside WSL).

### `files.upload` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in the answer |
| `pane` | `string?` | The agent's pane: the file goes in the worktree whose board row has the pane's workspace |
| `grove` | `string?` | Instead of `pane`, the row as [`grove.do`](#grove-actions) names it: its grove (needed when the bridge serves more than one) |
| `repo` | `string?` | ... its repo |
| `folder` | `string?` | ... and its folder |
| `name` | `string?` | The file's name. The bridge keeps letters, digits, `.`, `_` and `-` of it, sets the extension its bytes call for (a PNG named `shot.jpg` is saved `shot.png`; text with no extension gets `.txt`) and puts a timestamp and 4 random characters in front |
| `data` | `string` | The file's bytes in base64, at most 10 MB (10,485,760 bytes) decoded |

What may be attached is decided by the bytes, not the name: PNG, JPEG, GIF and WebP images, PDFs, and UTF-8 text with no NUL bytes (logs, code, JSON, Markdown). Anything else is refused: `Only images (PNG, JPEG, GIF, WebP), PDFs and text files can be attached.`; a HEIC photo: `HEIC and other camera formats can't be attached: send the photo as a JPEG or PNG.`

Answered with `files.uploaded`, or `error` with why: `no such pane`, `That pane isn't in a worktree on the board.`, `That worktree isn't on the board.`, `Which grove? This bridge serves more than one.`, `No file was sent (data is its bytes in base64).`, `That file is empty.`, `That file is over 10 MB.`, `data isn't base64.`, the type refusals above, `That worktree's folder isn't there.`, `This worktree's .grove isn't a folder: nothing was saved.` A bridge older than this answers `unknown message files.upload`: use `POST /upload` there.

```json
{"t":"files.upload","id":"a1","pane":"w1:p1","name":"screenshot.png","data":"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="}
```

### `files.uploaded` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | The request's |
| `grove`, `repo`, `folder` | `string` | The worktree it was saved in |
| `path` | `string` | Where it is, as the agent's machine names it (a Linux path for a WSL grove): put `@<path>` in a [`send`](#send-to-the-bridge) |
| `relative` | `string` | The same from the worktree's root, `.grove/attachments/<name>` |
| `name` | `string` | The saved file's name |
| `bytes` | `number` | Its size |
| `type` | `string` | What its bytes are: `image/png`, `image/jpeg`, `image/gif`, `image/webp`, `application/pdf` or `text/plain` |
| `image` | `boolean` | It is an image |

```json
{"t":"files.uploaded","id":"a1","grove":"local","repo":"demo","folder":"quick-Thing","path":"/home/me/dev/demo/quick-Thing/.grove/attachments/20261213093000-1a2b-screenshot.png","relative":".grove/attachments/20261213093000-1a2b-screenshot.png","name":"20261213093000-1a2b-screenshot.png","bytes":70,"type":"image/png","image":true}
```

## Chat

Claude Code, agy and OpenCode panes (`chat: true`) can be shown as a conversation instead of a terminal: the bridge reads the agent's transcript from disk (OpenCode's session database), read-only, and follows it. While a chat is open the bridge also reads the pane's screen for dialogs (`prompt`) and status lines (`status`, `agy`).

### `chat` (to the bridge)

Opens a pane's chat, closing any other this connection had. `pane: string`. Answered with `chat`, or `chat.unavailable` (possibly followed by `chat` later). When the pane's agent starts a new conversation (after `/clear`, another session or folder) the bridge reopens it by itself: a new `chat` with `reset: true` follows.

### `unchat` (to the bridge)

Closes the chat. No fields, no answer.

### `chat` (from the bridge)

Items of the conversation.

| Field | Type | Meaning |
| --- | --- | --- |
| `pane` | `string` | The pane |
| `reset` | `boolean` | `true`: these are the whole recent conversation (up to the last 400 items), replacing what you have. `false`: items new or changed since the last message |
| `items` | `ChatItem[]` | In order. An item whose `id` you have replaces it in place; a new one goes at the end |
| `removed` | `string[]?` | Ids of items that are gone (a queued message the agent has now picked up) |
| `meta` | `ChatMeta?` | Model and token counts, when they changed (always on a reset) |
| `guessed` | `boolean` | No session was reported for the pane, so this is the newest transcript in its folder |

`ChatItem`:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | Stable id |
| `kind` | `"user" \| "assistant" \| "thinking" \| "tool" \| "system" \| "card"` | What it is |
| `text` | `string?` | Markdown, for user, assistant, thinking and system |
| `tool` | `string?` | The tool's name, for `tool` |
| `summary` | `string?` | One line saying what the tool call does |
| `detail` | `string?` | What the call sent (a command, a diff), up to 6,000 characters |
| `result` | `{ok: boolean, text: string}?` | The tool's result once it arrives, text up to 6,000 characters |
| `ts` | `string?` | ISO time |
| `card` | `ChatCard?` | For `card`: a command's output drawn as its own element, below |
| `queued` | `boolean?` | A message you sent that the agent hasn't picked up yet |

`ChatCard` is one of, by `type`:
- `usage`: `plan?: string`, `limits: {label, pct, resets?}[]`, `breakdown: {name, pct}[]`, `session?: {costUsd?, durationMs?, linesAdded?, linesRemoved?, models: {name, costUsd, tokens}[]}`.
- `context`: `model?: string`, `used: string`, `total: string`, `pct: number`, `categories: {name, tokens: string, pct}[]`.
- `output`: `command?: string`, `text: string`.

A card of a type you don't know can be shown as its `text`, or skipped.

`ChatMeta`: `model?: string`, `context: number` (tokens in the context after the latest response), `totals: {input, output, cacheRead, cacheCreate, responses}` (numbers, over the whole conversation).

```json
{"t":"chat","pane":"w1:p1","reset":false,"guessed":false,"items":[
  {"id":"a1:0","kind":"tool","tool":"Bash","summary":"bun test","detail":"bun test","result":{"ok":true,"text":"12 pass"},"ts":"2026-11-28T09:30:00Z"}]}
```

### `chat.unavailable` (from the bridge)

The chat can't be shown (yet). `pane: string`, `reason: string` (a sentence to show), `waiting?: true`. With `waiting`, the bridge keeps looking for the transcript every 3 s and sends `chat` once it appears. Without it, it gave up: no such pane, an agent with no chat view, or the pane closed while the chat was open (`The pane closed.`).

### `prompt` (from the bridge)

The dialog on a blocked pane's screen (a permission ask, a question), read while a chat is open and sent each time it changes.

| Field | Type | Meaning |
| --- | --- | --- |
| `pane` | `string` | The pane |
| `prompt` | `ScreenPrompt \| null` | The dialog, or `null`: there is none now |

`ScreenPrompt`: `context: string` (the lines above the choices), `options: {index: number, label: string}[]`, `selected: number` (the option the cursor is on). A blocked pane whose choices can't be read still gets one, with `options: []` and its screen's last 12 lines as `context`: show it with a way to the terminal or Esc.

```json
{"t":"prompt","pane":"w1:p1","prompt":{"context":"Bash command\n  rm -rf build\nDo you want to proceed?","options":[{"index":0,"label":"Yes"},{"index":1,"label":"No, and tell Claude what to do differently (esc)"}],"selected":0}}
```

### `choose` (to the bridge)

Picks a dialog option. The bridge reads the screen again first and presses the arrow keys and Enter to reach it from where the cursor is now.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `pane` | `string` | The pane |
| `index` | `number` | The option's `index` |
| `label` | `string?` | Its `label`. If the option at `index` has another label now, nothing is pressed |

Answered with `ok`, or `error`: `That choice is no longer on screen.` or `The choices changed. Look again before you pick.`

### `status` (from the bridge)

Claude Code's status line data for a Claude chat (plan limits, cost, context), sent when it changes. It is there only if Claude Code's status line runs `scripts/statusline.ts`.

| Field | Type | Meaning |
| --- | --- | --- |
| `pane` | `string` | The pane |
| `status` | `LiveStatus \| null` | `null`: nothing recorded |

`LiveStatus`: `at: number` (ms, when the status line last ran; 0 when only the account's limits are known), `model?: string`, `modelName?: string`, `costUsd?: number`, `context?: {size?: number, pct?: number \| null}`, `limits: {fiveHour?, sevenDay?, spend?}`, each a `{pct: number (0–100), resetsAt?: number (Unix seconds)}`, `spend` also `usedUsd?`, `limitUsd?`, `period?`.

### `agy` (from the bridge)

An agy chat's mode, model and reasoning effort, read off its screen's last line, sent when they change. `pane: string`, `status: {mode: string, model: string, effort: string}`.

### `commands` (to the bridge)

The slash commands to offer for a pane. `pane: string`. Answered with `commands`.

### `commands` (from the bridge)

`pane: string`, `commands: {name: string, description: string, kind: "builtin" | "command" | "skill"}[]`. The agent's built-in commands, then the custom commands and skills it would find. Empty for an unknown pane or an agent with none.

## Spaces

herdr workspaces, made, renamed and closed from the phone. A space is named by its `workspace_id` key from `session`. Each is answered with `ok` (after the session view is reread, so a `session` with the change comes too) or `error`.

### `space.create` (to the bridge)

Opens a workspace in the bridge's own herdr. `id`, `label: string` (1 to 80 characters), `cwd?: string` (an absolute path, up to 500 characters). Errors: `Give the space a name (up to 80 characters).`, `The folder must be an absolute path.`

### `space.rename` (to the bridge)

`id`, `space: string` (a `workspace_id` key in the session, in any herdr), `label: string` (1 to 80). Errors: `no such space`, the name error above.

### `space.close` (to the bridge)

`id`, `space: string`. Closes the workspace and its panes. Error: `no such space`.

## The Grove board

The phone's mirror of `grove tui`: every worktree of every grove this bridge serves, with its agent, ticket and PR. The bridge reads `grove board --json` (the quick local read every 5 s, the full read with GitHub and the trackers every 60 s) only while at least one connection watches, and sends the board only when it changed.

A bridge serves one grove or several (`GM_GROVES`; a Windows PC with WSL has two). Everything grove-related carries the grove's `id`; with one grove its id is `local` unless configured otherwise.

### `grove.watch` (to the bridge)

Subscribes this connection to the board. No fields. Answered with `grove` at once if the bridge has a board, then on every change.

### `grove.unwatch` (to the bridge)

Unsubscribes. No fields, no answer. The board isn't read while nobody watches.

### `grove.refresh` (to the bridge)

Reads every grove's full board now (pull to refresh). No fields; the change, if any, comes as `grove`.

### `grove` (from the bridge)

Sent when what it shows changes. The board's `load` measurements (`at`, `cpuPercent`, `freeMemoryMB`) differ on every read, so a change in them alone is sent at most once a minute; `grove.refresh` sends the next read whatever changed.

| Field | Type | Meaning |
| --- | --- | --- |
| `groves` | `GroveInfo[]` | Every grove the bridge serves, in its order |
| `board` | `MergedBoard \| null` | Every readable grove's board, merged; `null` when none could be read |
| `error` | `string?` | Why no grove could be read (`The grove command isn't installed on this machine.`, `grove board failed: ...`) |

Nothing is sent until one grove has answered, or all have failed.

`GroveInfo`:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | The grove's id: letters, digits, `-` and `_`. Every grove-related message names a grove by it |
| `name` | `string` | What to call it: the grove's own name, else the configured one, else the id |
| `color` | `string` | `#rrggbb` for its badge, or `""` to pick one |
| `herdr` | `boolean` | The bridge shows its panes: it shares the bridge's herdr, or has its own the bridge reaches. Its rows' `workspace` are then `workspace_id` keys in `session`. `false`: its rows show their agent's state from grove, but open no pane |
| `herdrError` | `string` | Why its own herdr can't be reached right now (its panes are then missing from `session`), or `""`. Always `""` for a grove that shares the bridge's herdr. Sent again when it changes |
| `error` | `string` | Why it can't be shown (its last read failed, or `unsupported`), or `""` |
| `read` | `boolean` | Its board has been read and is in `board` |
| `unsupported` | `boolean` | It answered in a contract this bridge doesn't read; `error` says which. Nothing of it is drawn, and its actions, tickets and repos are refused with that reason |
| `features` | `GroveFeatures` | What it can do here. Always present |
| `version` | `string` | Its `grove_version`, from its board's `grove` object; `""` when it doesn't say, or before its board is read. For showing, never for switching features (`features` does that) |
| `contracts` | `{[name: string]: number} \| null` | The contract versions it says it speaks (`{"board": 1, "epic": 1, "info": 1}`); `null` when it doesn't list them (an older grove). For showing: what they mean for this bridge is `unsupported` and `features` |
| `plugins` | `PluginView[]?` | The plugins its pack declares, each with its panel and actions ([Plugins](#plugins)). Absent for a grove that declares none, so such a grove looks exactly as before |

`GroveFeatures`, from the `grove` object at the top of the grove's board (`grove info --json`'s). A grove that sends no such object, or one without `features`, has everything available and `trackers: null`, exactly as before features existed, except `handoff`, which came later and is off. Otherwise a feature it leaves out isn't available.

| Field | Type | Meaning |
| --- | --- | --- |
| `trackers` | `string[] \| null` | The trackers its repos use: `github`, `jira`, `none`. `null`: it doesn't say, so show whatever tickets come |
| `epics` | `{available: boolean, why: string}` | Epic plans and their actions. `why`: grove's reason when not available, or the bridge's when the grove's `epic` contract isn't one it reads |
| `herdr` | `{available, why}` | A herdr server answers the grove |
| `tasks` | `{available, why}` | Repos with grove tasks |
| `serve` | `{available, why}` | Repos with a `serve` task |
| `handoff` | `{available, why}` | Continuing a worktree's change on another machine: the `handoff` and `continue` actions ([Continuing on another machine](#continuing-on-another-machine)). Off unless the grove lists it; also off, with why, when its `handoff` contract isn't version 1 |

Key a row's features by its `grove`, and draw a feature only where its grove has it (no epic chip in a grove without epics). With one grove, show no grove picker or badges; with two or more, say which grove everything is in.

```json
{"t":"grove","groves":[{"id":"local","name":"Laptop","color":"","herdr":true,"herdrError":"","error":"","read":true,"unsupported":false,
  "features":{"trackers":["github"],"epics":{"available":false,"why":"no tracker with epics"},"herdr":{"available":true,"why":""},"tasks":{"available":true,"why":""},"serve":{"available":false,"why":"no repo has a serve task"}},"version":"1.0.0","contracts":{"board":1,"epic":1,"info":1}}],
 "board":{"groveName":"Laptop","at":1764322200000,"remote":true,"herdr":true,"rows":[],"reviews":[],"mine":[],"notes":[]}}
```

`MergedBoard`:

| Field | Type | Meaning |
| --- | --- | --- |
| `groveName` | `string` | The grove's own name, with one grove; `""` with several |
| `at` | `number` | When the newest board was read (ms) |
| `remote` | `boolean` | The network-sourced fields (PRs, tickets, review requests) have been read |
| `herdr` | `boolean` | Every grove read its herdr |
| `rows` | `GroveRow[]` | The worktrees |
| `reviews` | `{grove, repo, number, title, url, author, draft}[]` | PRs waiting for my review (each once, from the first grove that has it) |
| `mine` | `{grove, repo, number, title, url, review, draft, failing}[]` | My open PRs (each once) |
| `botSkipped` | `{grove, repo, number, sha, mode, why, title, url}[]?` | The open PRs the review bot skipped (`mode` `skip`) or light-reviewed (`light`) at their current head, in a repo with `autoReview` and `autoReviewTiers`. Absent when there are none; act on one with `review-press`. Each once |
| `notes` | `string[]` | What couldn't be read, to show as is (`review requests not read: ...`), prefixed with the grove's name when there are several |
| `load` | `object`, optional | The machine's load as grove reports it (`grove load --json`: `freeMemoryMB`, `agents`, `room`, ...), passed on unchanged for other machines' groves to balance work (`--machine auto`); from the first grove that sends one, absent when none does |

`GroveRow`, one worktree:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | Unique across groves (the grove's id, a NUL character, grove's own row id). Opaque |
| `grove` | `string` | The grove it's in |
| `repo`, `folder`, `path`, `branch` | `string` | Where it is. `repo` and `folder` are what actions name |
| `kind` | `string` | grove's kind: `main`, `quick`, `review`, a ticket's, ... |
| `state` | `string` | grove's state: `active`, `in review`, `parked`, `stale`, `done`, `reviewed`, ... Show unknown states as they are |
| `agent` | `string` | What grove says of its agent, to show |
| `agentTop` | `string` | The most urgent state of its agents: `blocked`, `working`, `done`, `idle`; `-` or `""` when no workspace is open |
| `workspace` | `string \| null` | Its workspace's key as `session` names it (`w8`, or `wsl/w8` for a grove with its own herdr): its panes are the session's panes with that `workspace_id`. `null` when it has none open, or its grove's `herdr` is `false` |
| `ticket`, `ticketStatus`, `ticketUrl` | `string` | Its ticket's key, status in the tracker, and URL (GitHub issues only) |
| `summary` | `string` | The ticket's summary |
| `pr` | `{number, state, draft, decision, url, title, checks: {passed, failed, pending}} \| null` | Its PR: `state` is GitHub's (`OPEN`, `MERGED`, `CLOSED`), `decision` its review decision (`APPROVED`, `CHANGES_REQUESTED`, `REVIEW_REQUIRED` or `""`) |
| `ahead`, `behind`, `dirty` | `number` | Commits ahead of and behind its base, changed files |
| `base` | `string` | The branch it was cut from |
| `epic` | `string` | The epic it belongs to, or `""` |
| `epicBranch` | `boolean` | It is the epic's integration branch |
| `needsYou` | `boolean` | grove says it waits on you |
| `pinned` | `boolean?` | It is pinned ([Pins, names and the order by use](#pins-names-and-the-order-by-use)). `pinned`, `name` and `use` come together; absent from a grove older than `grove pins` |
| `name` | `string?` | The name it was given, or `""` |
| `use` | `number?` | Its order by use: higher is more used, `0` is never |
| `removing` | `boolean` | A removal is pending |
| `model` | `string` | Its agent's model |
| `urls` | `string[]` | Addresses of what grove started in it (`grove serve`) |
| `running` | `boolean` | Something grove started runs in it |
| `nudge` | `{number, reviewers: string[], review, waitingDays} \| null` | My open PR on it, for a reviewer nudge |
| `helpers` | `RowHelper[]?` | The task's [helpers](../README.md#grove-helper), which have no row of their own. Absent for a task with none, and from an older grove |
| `helperCount` | `number?` | How many there are; comes with `helpers` |
| `modes` | `{agent, mode, native, from}[]?` | Each agent running in it with its permission mode, as grove says it (`grove board --json`'s `modes`): `agent` its kind, `mode` grove's name (`ask`, `edits`, `auto`, `full`, or the agent's own name for one grove has none for, such as `plan`; shown as it comes), `native` the agent's own name for it, `from` where grove read it (`grove`, `transcript`, or `""`). Absent when its grove sends none (an older grove, or no agent running): treat it as unknown |
| `plugins` | `RowPlugin[]?` | What its grove's plugins say of it: `{id, name, badges: {text, tone}[], links: {label, url}[]}` per plugin that says something ([Plugins](#plugins)). Absent when none does |

`RowHelper`, one helper of the row's task:

| Field | Type | Meaning |
| --- | --- | --- |
| `name` | `string` | Its name in its task |
| `task` | `string` | Its part of the work, cut at 2000 characters; `""` from an older grove |
| `stage` | `string` | `queued` (waits for room), `working`, `waiting_leader` (it asked its leader and rests), `waiting_user` (at a prompt only the user can answer), `done` or `stopped`; `""` from an older grove. Show an unknown one as it is |
| `merged` | `boolean` | It committed work, and all of it is in the branch it was cut from |
| `agent` | `string` | Its agent's kind |
| `pane` | `string` | Its pane's key, `""` while it has none or its grove's `herdr` is `false` |
| `chat` | `boolean` | `pane` can be shown as a chat |

A helper's `pane` is used like any other pane: `chat`, `unchat`, `watch`, `send`, `keys`, `choose` and `commands` take it, and `chat`, `prompt` and `frame` answer. The session lists it only while it waits at a prompt, so the row is the way to it. To answer a helper's prompt from its task's row: take the helper whose `stage` is `waiting_user` (name it from `name`), send `chat` for its `pane`, and answer the `prompt` with `choose`; where `chat` is `false`, `watch` the pane and answer with `keys`. The row's `needsYou` is true meanwhile. The MCP tools never type into or answer a helper.

```jsonc
// part of a GroveRow
{"helperCount":1,"helpers":[{"name":"tests","task":"Write the tests for the parser","stage":"waiting_user","merged":false,"agent":"claude","pane":"w1:p3","chat":true}]}
```

## Grove actions

Everything that changes a grove is one message, `grove.do`, with an `action`. The bridge checks the fields, runs one fixed `grove` subcommand (never a shell, never `--force`), and answers with `grove.result` carrying grove's own output. grove decides: its checks and refusals come back as they are, and the client shows them.

### `grove.do` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in `grove.result` |
| `action` | `string` | One of the actions below |
| `grove` | `string?` | The grove to run it in. Required when the bridge serves more than one (`Which grove? This bridge serves more than one.`); the worktree, repo or epic is checked against that grove only |
| ... | | The action's fields |

| Action | Fields | Runs |
| --- | --- | --- |
| `new-quick` | `repo`, `name` (1–40 letters, digits, hyphens) | `grove new-quick <repo> <name>` |
| `new-ticket` | `repo`, `key` (`GH-12`, `#12`, `12` or `PROJ-123`), `name?` | `grove new-ticket <repo> <key> [<name>]` |
| `new-review` | `repo`, `number` (a PR number, digits) | `grove new-review <repo> <number>` |
| `review-press` | `repo`, `number` (a PR number, digits), `sha?` (hex: only while the PR is still at it) | `grove review-press <repo> <number> [--sha <sha>]`: the Run full review button, which labels the PR `full-review` so the watcher queues the full review. grove refuses a repo without `autoReviewTiers`, a closed PR and a head that moved |
| `issue-new` | `repo` (tracked in GitHub Issues), `title` (1–200), `body?` (up to 8,000), `start?: true`, `name?` | `gh issue create` (assigned to me); with `start`, then `new-ticket` for it. `out` is the issue's URL, or what starting it said |
| `open` | `repo`, `folder` | `grove open <repo> <folder> --no-focus` |
| `close` | `repo`, `folder` | `grove close <repo> <folder>`: park it, closing its workspace |
| `stop` | `repo`, `folder` | `grove stop <repo> <folder>`: stop what grove started in it |
| `remove` | `repo`, `folder`, `closeHolders?: true` | `grove remove <repo> <folder> [--close-holders]` |
| `model` | `repo`, `folder`, `model` | `grove model <model> <repo> <folder>` |
| `switch-agent` | `repo`, `folder`, `agent` (an agent kind: letters, digits, hyphens, up to 30), `model?` | `grove switch-agent <repo> <folder> <agent> [--model <model>]`: grove stops the worktree's agent and starts `agent` with a note of what was done (never `--force`, never `--note-only`). Up to 120 s. Which agents exist, and whether this one can switch now (busy, a review checkout, no herdr), is grove's to say: its refusal comes back as it is |
| `switch` | `repo`, `folder` (or `desk: true` for the Desk), `to` (an agent kind), `account?` (an account name from the grove's `config.json`), `model?` | `grove switch <repo>/<folder> --to <to> [--account <account>] [--model <model>]` (`grove switch desk --to ...`): carries the session across agents or accounts with a handoff note. grove waits for the old agent to settle (refusing when it is still working or waiting at a prompt after the wait, unless it shows a usage limit), sends it Escape to cancel an automatic continue, then closes its pane and starts the new agent. Only `grove failover` goes further and confirms the old agent stopped before starting the new one. Never `--yes`. Up to 180 s |
| `switch-bulk` | `from`, `to` (agent kinds), `limited?` (default true: only sessions whose agent shows a real usage limit; `false` for all), `scope?`, `repo?`, `account?` | `grove switch --from <from> --to <to> [--limited] [--scope <scope>] [--repo <repo>] [--account <account>]`. Not tied to a worktree: no `folder`. Up to 300 s |
| `mode` | `repo`, `folder`, `mode` (`ask`, `edits`, `auto` or `full`) | `grove mode <repo> <folder> <mode>`: the worktree's agent in that permission mode. Whether this agent can take it (the nearest safer one, a restart it can't do on Windows) is grove's to say |
| `nudge` | `repo`, `number`, `message` (1–2,000) | `grove nudge <repo> <number> --message <message>`: a comment on the PR |
| `prune` | (none) | `grove remove` for every `done` and `reviewed` worktree, one at a time. With no `grove` on a bridge with several, in every grove |
| `policy-set` | `repo`, `key`, `value` | `grove policy <repo> --set <key>=<value>`. `key`: `scope` (`work`, `personal`), `defaultChange` (`ticket`, `quick`), `directPush`, `autoReview` (`true`, `false`), `tracker` (`none`, `github:<owner>/<name>`, `jira:<PROJECT>`) |
| `add-repo` | `repo` (a name), `url?` (an https or ssh clone URL), `scope?`, `tracker?`, `defaultChange?`, `directPush?: true` | `grove add-repo <repo> [<url>] [--scope ...] [--tracker ...] [--default-change ...] [--direct-push]` |
| `epic-add` | `epic`, `summary` (1–200) | `grove epic <epic> --add=<summary>` |
| `epic-start` | `epic`, `key`, `anyway?: true` | `grove epic <epic> --start <key> [--anyway]` |
| `epic-merge` | `epic`, `key`, `anyway?: true` | `grove epic <epic> --merge <key> [--anyway]` |
| `epic-done` | `epic`, `key`, `anyway?: true` | `grove epic <epic> --done <key> [--anyway]` |
| `handoff` | `repo`, `folder`, `note?` (up to 2,000) | `grove handoff <repo> <folder> --json [--note=<note>]`: checks the worktree is clean and its branch pushed, changes nothing. `grove.result` carries `handoff` |
| `continue` | `command` (a `handoff`'s `command`, as it came) | That command, checked and rebuilt: `grove new-ticket\|new-quick <repo> ... --from-branch [--base <branch>] [--agent <kind>] [--note=<note>]` |

The bridge refuses, without running grove, any action in an `unsupported` grove (with its `error`), an `epic-*` action in a grove without epics (`Epics aren't available here: <why>`, or `in <grove>` with several), `switch` or `switch-bulk` with an agent that isn't a name (`That isn't an agent name.`), an `account` that isn't one (`That isn't an account name.`) or a `scope` that isn't one (`That isn't a scope.`), `switch-bulk` with a `repo` grove doesn't list (`Unknown repo.`), `switch-agent` with an `agent` that isn't a name (`That isn't an agent name.`) or a `model` that isn't one (`That isn't a model name.`), `mode` with a `mode` that isn't one of the four (`That isn't a permission mode.`), `handoff` or `continue` in a grove without `handoff` (`Continuing work on another machine isn't available here: <why>`), a `continue` command that isn't a hand-over or names a repo that grove doesn't have, a `repo` grove doesn't list (`Unknown repo.`), a `folder` not on that grove's board (`That worktree isn't on the board.`), an epic not on its board, a step not in the epic's plan, and any field that doesn't fit; the refusal comes back as `grove.result` with `ok: false`.

```json
{"t":"grove.do","id":"1764322200000","action":"remove","grove":"local","repo":"app","folder":"quick-Example"}
```

### `grove.result` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | The request's `id` |
| `action` | `string` | The request's `action` |
| `grove` | `string?` | The request's `grove`, as sent |
| `ok` | `boolean` | grove did it |
| `out` | `string` | What grove printed (stdout and stderr, colours stripped, the last 1,500 characters), or the bridge's refusal. Show it: it says what happened or why not |
| `handoff` | `HandoffDoc?` | Only a `handoff` that grove allowed: what continues the work elsewhere (below) |

Actions take seconds to minutes (starting a ticket installs dependencies; `add-repo` clones): wait at least 5 minutes before giving up on an answer. The board is reread after each action, so its change arrives as `grove`.

```json
{"t":"grove.result","id":"1764322200000","action":"remove","grove":"local","ok":false,"out":"quick-Example isn't merged: refusing to remove it."}
```

### Continuing on another machine

A change started on one machine can go on on another: its branch travels through origin, never a process or a folder. The client does it in two `grove.do`s, one on each bridge; the groves never talk to each other.

1. **`handoff`** on the bridge of the worktree's grove. grove checks the worktree is clean and its branch fully pushed, and commits, pushes and stops nothing. Refused (uncommitted changes, unpushed commits, no branch on origin), `ok` is `false` and `out` is grove's `why` as it printed it: show it. Allowed, `out` says so and `handoff` is a `HandoffDoc`:

| Field | Type | Meaning |
| --- | --- | --- |
| `repo`, `folder`, `branch` | `string` | The worktree and its branch |
| `base` | `string` | The branch it merges into (`main`, or an epic's integration branch) |
| `head`, `subject` | `string` | The commit it is at, and its subject |
| `behind` | `number` | Commits origin has that this worktree lacks: the other machine continues from origin's |
| `note` | `string` | The hand-over note, as given |
| `command` | `string[]` | What continues it on another machine: `["grove", "new-ticket"\|"new-quick", <repo>, ..., "--from-branch", ...]`. Send it, unchanged, as the next step's `command` |

2. **`continue`** on the bridge of the grove picked to go on in (any grove whose `features.handoff` is available, on any bridge), with `command`. The bridge passes on only `new-ticket` / `new-quick` with `--from-branch`, `--base`, `--note` and `--agent`, each checked, and refuses anything else. That grove checks out the pushed branch as a worktree and starts its agent with the hand-over as its brief; it refuses if origin has no such branch or the folder is already there.

The first machine's worktree is left as it is. Leave it idle; once the work goes on elsewhere, its agent can be parked (`close`), and the worktree removed after the PR merges.

```json
{"t":"grove.do","id":"7","action":"handoff","grove":"desk","repo":"app","folder":"GH-12-Widget","note":"Tests for the empty state are left."}
{"t":"grove.result","id":"7","action":"handoff","grove":"desk","ok":true,"out":"GH-12-Widget is on origin and its worktree is clean: it can be continued on another machine.\nAt 0123456789 Draw the widget's first frame.",
 "handoff":{"repo":"app","folder":"GH-12-Widget","branch":"GH-12-Widget","base":"main","head":"0123456789abcdef0123456789abcdef01234567","subject":"Draw the widget's first frame","behind":0,"note":"Tests for the empty state are left.",
  "command":["grove","new-ticket","app","GH-12","Widget","--from-branch","--note","Tests for the empty state are left."]}}
{"t":"grove.do","id":"8","action":"continue","grove":"home","command":["grove","new-ticket","app","GH-12","Widget","--from-branch","--note","Tests for the empty state are left."]}
```

## Pins, names and the order by use

A bridge that lists `pins` in `bridge.extensions` keeps, with grove (`grove pins`), the pins and given names of the agents on its machine, and how much each is used, so every phone and `grove tui` show the same. Without the extension a client keeps its own, as before. `GM_PINS=off` leaves it out. Only counts and times are kept, on that machine; nothing is sent anywhere else.

An agent is named either by its **pane** (`pane`, a `pane_id` of `session`) or by its **worktree** (`grove`, `repo`, `folder`, as `grove.do` names a board row; `grove` may be left out when the bridge serves one). What is said of it is kept with its conversation and its worktree (for a pane in no worktree, with the pane), so it survives a new session there and a herdr restart. The agents of one worktree share its pin and name.

`PinnedAgent`: `grove: string`, `pane: string?` (when it was named or listed by pane), `repo: string` and `folder: string` (`""` for a pane in no worktree), `name: string` (`""` for none: the client names it as it does on its own), `pinned: boolean`, `use: number`.

**`use`** is for ordering only: higher is more used, `0` is never (or long ago). It already allows for age (a count of opens halves every 3 days; opens within 10 minutes count as one), so compare it, never decay it. It changes only when the agent is opened, and can be compared across groves and machines.

**The order** a page draws, ties kept in the order it has today:

1. Pinned.
2. Needs you (a pane `blocked` or `done`; a board row's `needsYou`).
3. Everything else by `use`, highest first. `active` and `in review` are one list.
4. `parked`, then `stale`, `done`, `reviewed`, `removing`, each by `use`.

Within the first two, by `use` too. An epic's steps stay under their integration branch.

**Rows never move by themselves.** Take the order when the page is opened or refreshed, and keep it until the next: a `use`, `pinned` or `state` that changes in between redraws the row where it is. A new agent, or one that starts to need you, is still shown at once, and the person's own pin moves the row.

### `pins.get` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `grove` | `string?` | Only this grove's; else every grove's |

Answered with `pins`. Nothing is pushed when another client changes something: ask when the page is opened or refreshed. Board rows carry the same fields and arrive as `grove` does.

```json
{"t":"pins.get","id":"p1"}
```

### `pins` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | From `pins.get` |
| `agents` | `PinnedAgent[]` | One per agent pane, each with its `pane` |
| `errors` | `string[]` | Why a grove's couldn't be read, to show as is |

```json
{"t":"pins","id":"p1","agents":[
  {"grove":"local","pane":"w1:p1","repo":"app","folder":"quick-Example","name":"Login page","pinned":true,"use":6912.585},
  {"grove":"local","pane":"w2:p1","repo":"","folder":"","name":"","pinned":false,"use":0}],"errors":[]}
```

### `pins.pin` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `pane` | `string?` | The agent's pane, or else `repo` and `folder` |
| `grove`, `repo`, `folder` | `string?` | The agent's worktree |
| `pinned` | `boolean` | `true` to pin, `false` to unpin |

```json
{"t":"pins.pin","id":"p2","pane":"w1:p1","pinned":true}
{"t":"pins.pin","id":"p3","grove":"local","repo":"app","folder":"quick-Example","pinned":false}
```

### `pins.name` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `pane` | `string?` | The agent's pane, or else `repo` and `folder` |
| `grove`, `repo`, `folder` | `string?` | The agent's worktree |
| `name` | `string` | The name, at most 60 characters; `""` takes it away |

```json
{"t":"pins.name","id":"p4","pane":"w1:p1","name":"Login page"}
```

### `pins.open` (to the bridge)

The person opened the agent (its chat or its terminal): one use. Send it once per opening, not on reconnects or refreshes.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `pane` | `string?` | The agent's pane, or else `repo` and `folder` |
| `grove`, `repo`, `folder` | `string?` | The agent's worktree |

```json
{"t":"pins.open","id":"p5","pane":"w1:p1"}
```

### `pins.import` (to the bridge)

The pins and names a client kept on its own, sent once to each bridge. **What grove already has wins**: an item fills in only what was never said of that agent, so an unpin or a cleared name is not undone, and sending it again changes nothing.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `items` | `{pane?, session?, name?, pinned?}[]` | At most 500. `session` is the pane's `session.value`, `pane` its `pane_id`: give what the client has, either or both. Only `pinned: true` is taken. An item whose `session` is not running now is kept under that session alone, its `pane` set aside |

Answered with `pins.result` (no `agent`): `ok`, or why some grove didn't take its items, in which case send them again later.

```json
{"t":"pins.import","id":"p6","items":[
  {"session":"0f3c2a10-0000-4000-8000-000000000001","name":"Login page","pinned":true},
  {"pane":"w1:p1","pinned":true}]}
```

### `pins.result` (from the bridge)

The answer to `pins.pin`, `pins.name`, `pins.open` and `pins.import`.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | From the message |
| `ok` | `boolean` | It was kept |
| `error` | `string?` | Why not, to show as is (`no such pane`, `This grove is older than grove pins: update grove.`) |
| `agent` | `PinnedAgent?` | The agent as it is now (with `pane` when named by pane); not for an import |

```json
{"t":"pins.result","id":"p2","ok":true,"agent":{"grove":"local","pane":"w1:p1","repo":"app","folder":"quick-Example","name":"Login page","pinned":true,"use":6912.585}}
{"t":"pins.result","id":"p5","ok":false,"error":"no such pane"}
```

## Tasks for a linked machine

A repo's [task](../README.md#grove-task) can run on a linked machine's grove, for a build that machine has the cores for: `grove task --on <machine> <task>`. It is opt-in on both ends: nothing sends `task.run` unless asked, and a bridge that doesn't know it answers `error` (`unknown message task.run`) with the same `id`. The commit travels through origin, never a folder: grove there keeps one checkout per branch (`build-<branch>`, detached at the commit, made the first time and reused, so a build there is incremental), runs the task in it, and sends back the files the task was asked to make. The run stops when the connection closes. Up to two run at once per bridge.

### `task.run` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in every answer |
| `grove` | `string?` | The grove to run it in (required when the bridge serves more than one) |
| `repo` | `string` | A repo that grove lists |
| `commit` | `string` | The full 40-character hash, pushed to origin |
| `name` | `string` | The task's name |
| `args` | `string[]?` | Passed to the task (up to 32, each up to 500 characters) |
| `outputs` | `string[]?` | Files the task makes, relative to its checkout (up to 32; no `..`, no drive or backslash), sent back when it succeeds |
| `branch` | `string?` | Names the checkout (`build-<branch>`); default the commit's first 8 characters |

Runs `grove remote-task [--output=<path>]... [--branch=<branch>] <repo> <commit> <name> -- <args>`. Refused (a `task.end` with `ok: false` and the reason, nothing run): a grove that isn't served or is unsupported, a repo grove doesn't list, a field that doesn't fit, a third task at once.

### `task.out` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | The request's `id` |
| `text` | `string` | The next piece of the task's output, stdout and stderr together, as it came (a line, or the part of one so far) |

### `task.file` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | The request's `id` |
| `path` | `string` | The output's path, as asked |
| `offset` | `number` | Where this piece starts in the file (pieces come in order) |
| `size` | `number` | The file's whole size in bytes |
| `data` | `string` | The piece, base64 (up to 192 KiB of file) |
| `last` | `boolean` | This is the file's last piece |

Sent only after the task exited 0. A client keeps each file apart until `task.end` says `ok`.

### `task.end` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | The request's `id` |
| `ok` | `boolean` | The task exited 0 and made every output |
| `code` | `number?` | The task's exit code |
| `missing` | `string[]?` | Outputs the task didn't make |
| `message` | `string?` | Why not, when not `ok` |

Every `task.run` ends with exactly one, unless the connection closes first (then the client knows the run is lost and its files are partial).

```json
{"t":"task.run","id":"b1","grove":"local","repo":"app","commit":"0123456789abcdef0123456789abcdef01234567","name":"build","args":["-j8"],"outputs":["out/Image"]}
{"t":"task.out","id":"b1","text":"  CC  init/main.o\n"}
{"t":"task.file","id":"b1","path":"out/Image","offset":0,"size":5,"data":"aGVsbG8=","last":true}
{"t":"task.end","id":"b1","ok":true,"code":0}
```

## Plugins

A grove's pack can declare plugins (grove plugin contract 1): programs that add badges and links to worktree rows, a panel of their own, and actions. grove only lists them (`grove info --json`, `features.plugins`: `id`, `name`, `command`, `contract`, `available`, `why`) and never runs one. The bridge does, per grove, with no shell and a timeout:

- `<command> grove-plugin status --json`, read with the board while a client watches it (`grove.watch`), at most every 15 seconds, and again after each of its actions and on `grove.refresh`. Never for notifications alone.
- `<command> grove-plugin action <id> --json [--row <repo>/<folder>] [--arg <name>=<value>]...`, for `plugin.do`.

A WSL grove's plugins run inside WSL, as its grove does; any other grove's on the bridge's machine. What a plugin prints is read like grove's JSON: the fields of contract 1, each checked and trimmed (links only `http` and `https`), the rest ignored. Nothing in the bridge or the app knows any particular plugin.

`PluginView`, one plugin of a grove (`GroveInfo.plugins`):

| Field | Type | Meaning |
| --- | --- | --- |
| `id`, `name` | `string` | The plugin, as the grove declares it. `id` is what `plugin.do` names |
| `available` | `boolean` | It can run here: grove found its command, and it speaks plugin contract 1 |
| `why` | `string` | Why not, when it isn't available (grove's reason, or the contract it speaks): say it where its panel would be |
| `error` | `string` | Why its last status couldn't be read, or `""`. The last good status stays, under it |
| `read` | `boolean` | Its status has been read at least once |
| `panel` | `{title, items: {title, subtitle, url, actions: string[]}[]} \| null` | Its panel. An item's `url` is `""` or an http(s) link; its `actions` are ids of this plugin's `panel` or `global` actions |
| `actions` | `PluginAction[]` | What it offers: `{id, label, scope, confirm, args}`. `scope`: `row` (offered on each worktree of its grove), `panel` (on panel items), `global` (on the panel). `confirm`: ask this before running it, or `""`. `args`: `{name, label, type: "string" \| "enum", options: string[], required}` |

A badge's `tone` is `info`, `attention` or `warn` (anything else arrives as `info`).

### `plugin.do` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in `plugin.result` |
| `grove` | `string?` | The plugin's grove; required when the bridge serves more than one |
| `plugin` | `string` | The plugin's `id` |
| `action` | `string` | One of the `actions` its latest status declared |
| `row` | `string?` | `<repo>/<folder>` of a worktree on that grove's board: required for a `row` action, refused for any other |
| `args` | `{[name: string]: string}?` | Values for the action's declared `args`: required ones present, an `enum` one among its `options`, up to 2,000 characters each. Each reaches the plugin as one `--arg <name>=<value>` argument |

The bridge refuses, without running the plugin, a plugin the grove doesn't declare (`That plugin isn't one this grove has.`), one that isn't available (with its `why`), an action its latest status doesn't declare, a `row` not on the grove's board (`That worktree isn't on the board.`), and an arg it didn't declare or that doesn't fit.

```json
{"t":"plugin.do","id":"1764322200000","grove":"local","plugin":"rooms","action":"post","row":"app/GH-12-Widget","args":{"message":"Tests are green."}}
```

### `plugin.result` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id`, `grove`, `plugin`, `action` | | As asked |
| `ok` | `boolean` | The plugin did it |
| `message` | `string` | What the plugin said (its `message`, or its `{error, message}` on failure), or the bridge's refusal. Show it as it is |
| `url` | `string` | A link the plugin returned (http or https), or `""`: offer to open it |

An action may take up to 15 seconds. Its plugin's status is read again afterwards, so its change arrives as `grove`.

```json
{"t":"plugin.result","id":"1764322200000","grove":"local","plugin":"rooms","action":"post","ok":true,"message":"Posted.","url":"https://rooms.example.test/app/GH-12"}
```

## Epics

An epic is a big task whose steps merge into one integration branch. A board row's `epic` names it; its plan comes from `grove epic <EPIC> --json`. Only an epic the board shows can be read.

### `epic.get` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `epic` | `string` | The epic's key |
| `grove` | `string?` | The grove whose board shows it. Required with several groves |
| `force` | `boolean?` | Read it now; otherwise a read from the last 10 s may answer |

### `epic` (from the bridge)

`epic: string`, `grove: string` (as asked, `""` if none), and either `plan: EpicPlan` or `error: string` (`That epic isn't on the board.`, `Which grove? ...`, `Epics aren't available here: <why>` for a grove without epics, or grove's own last line).

`EpicPlan`:

| Field | Type | Meaning |
| --- | --- | --- |
| `epic`, `summary`, `status` | `string` | The epic |
| `jira` | `boolean` | Its tracker could be read; `jiraWhy: string` why not |
| `repo`, `branch`, `branchKey`, `branchFolder` | `string` | The integration branch, its ticket and worktree |
| `ahead`, `behind` | `number \| null` | The branch against main; `null` when grove couldn't count |
| `pr` | `EpicPr \| null` | The integration PR; `prWhy: string` why there's none |
| `rows` | `EpicRow[]` | The plan's steps, in order |
| `steps`, `done` | `number` | How many steps, how many done |
| `open` | `string[]` | The keys of steps not finished, in order |
| `branchOpen` | `boolean` | The branch's worktree exists |
| `warnings` | `string[]` | To show as is |
| `herdrWhy` | `string` | Why herdr couldn't be read, or `""` |

`EpicRow`: `key: string | null` (`null` for a worktree cut from the branch that names no ticket), `isBranchTicket: boolean`, `status`, `summary`, `worktrees: {repo, path, folder, branch, elsewhere, agent, pending}[]`, `pr: EpicPr | null`, `waitsOn: {key, status}[]`, `stray: boolean` (cut from the branch but no step of the epic).

`EpicPr`: `number`, `state` (grove's words: `draft, review required`), `ghState` (`OPEN`, `MERGED`, `CLOSED`), `draft`, `review`, `mergeable`, `checks`, `base`, `url`, `title`, `elsewhere` (it targets another branch than it should).

Steps are changed through `grove.do` (`epic-add`, `epic-start`, `epic-merge`, `epic-done`). When grove refuses one it would do with `--anyway`, `out` says so; show the refusal first, then offer to send the same action again with `anyway: true`.

## Switching agents

`grove switch` carries a Desk or worktree session from one agent to another, or to another account, with a handoff note; `grove failover` does it by itself, when the owner's own `config.json` says so, after an agent hits a usage limit. Both leave one line each in a timeline that `grove timeline --json` reads: one thread per Desk or worktree, across providers. Additive: a bridge that doesn't know `switch.get` answers `unknown message switch.get`, and an older grove answers `switch` with an `error`.

### `switch.get` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `grove` | `string?` | The grove to read. Required with several groves |

### `switch` (from the bridge)

`grove: string` (as asked, `""` if none), and either `threads: SwitchThread[]` or `error: string` (`Which grove? ...`, or grove's own last line, as `grove timeline` isn't in an older grove). The threads come from `grove timeline --json`, newest thread first; the shared vector `protocol/v1/vectors/switch-timeline.json` holds grove's output and the threads read from it, byte for byte.

`SwitchThread`:

| Field | Type | Meaning |
| --- | --- | --- |
| `target` | `string` | `<repo>/<folder>`, or `desk` |
| `owner` | `string` | The agent that has it now, when failover knows; otherwise `""` |
| `phase` | `string` | failover's state for it: `switching`, `failed-over`, `handing-back`, `returned`, `exhausted`, or `""` |
| `events` | `SwitchEvent[]` | Oldest first |

`SwitchEvent`: `at: number` (epoch seconds), `event: string` (`switch`, `failover`, `handBack`, `stopped`, `refused`, `settled`, `abandoned`, `dropped`; show one you don't know as its name), `from`, `to`, `account`, `via` (`manual` for a `switch`), `why`, `agent`, `owner`: all `string`, `""` when grove gave none. Show `why` as it is: it is grove's own reason.

Switching is changed through `grove.do` (`switch`, `switch-bulk`); a switch that grove refuses (an agent still working after the wait, no herdr, an unknown account) comes back as `grove.result` with `ok: false`.

## Tickets and repos

### `tickets.list` (to the bridge)

The open tickets of every repo grove tracks: GitHub issues through `gh`, Jira issues through Jira's API (the bridge needs `JIRA_SITE`, `JIRA_EMAIL`, `JIRA_API_TOKEN`). `force?: boolean` (otherwise a read from the last 60 s may answer), `grove?: string` (one grove; default every grove).

### `tickets` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `repos` | `{grove, name}[]` | Every repo of the groves asked |
| `tickets` | `TicketRow[]` | Newest update first |
| `errors` | `string[]` | Repos or groves that couldn't be read, to show as is |

`TicketRow`: `grove`, `source` (`github`, `jira`), `repo`, `key` (`GH-12` or `PROJ-123`, as a worktree's ticket reads), `start` (what `new-ticket`'s `key` takes: `#12` or `PROJ-123`), `title`, `status` (Jira's status; `open` for GitHub), `labels: string[]`, `url`, `updatedAt` (ISO).

### `repos.list` (to the bridge)

Every repo grove knows, with its policy, from `grove policy`. `force?: boolean` (otherwise a read from the last 30 s may answer), `grove?: string`.

### `repos` (from the bridge)

`repos: {grove, name, from, scope, tracker, defaultChange, directPush: boolean, autoReview: boolean, ticketsFolder}[]`, `error: string` (`""`, or every grove's failure joined by spaces).

## Usage

### `usage.summary` (to the bridge)

This machine's usage: the tokens its agents used, how much of their input came from the prompt cache, and what the same tokens would cost at the API's list prices. `id?: string` (echoed back), `days?: number` (1 to 90, default 7: today and the days before it), `force?: boolean` (read the transcripts now; otherwise a read from the last 5 s may answer). The bridge reads the transcripts the agents already write (Claude Code's JSONL files, OpenCode's database, Antigravity's conversation databases) incrementally, so the first answer after a long time costs one pass over what was added and the rest almost nothing. Of an Antigravity conversation that changed, only the recent rows are read again, and all of it when its earlier history was rewritten; while it has only been read in part, all of it is also read again about every ten minutes (when a summary is asked for), so a count agy changed far back shows up then. Antigravity's databases are not documented by Google: a record that doesn't look as expected is left out, so a changed format shows fewer numbers, not wrong ones.

One bridge answers for its own machine only. A client with several bridges sends this to each and merges the answers: every count and `costUsd` is additive, so sum them, key rows by their name (`day`, `agent`, `model`, `repo`, `worktree`) and work a rate out from the sums (the Python client's `merge_usage` does).

### `usage` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | The request's `id`, when it had one |
| `machine` | `string` | This bridge's name (`bridge.name`) |
| `at` | `string` | When it was worked out (ISO) |
| `days`, `since` | `number`, `string` | The window: `days` days, from the UTC day `since` (`YYYY-MM-DD`) through today. Days are UTC days on every machine, so machines merge |
| `today`, `total` | `UsageBucket` | The UTC day today, and the whole window |
| `byDay` | `({day} & UsageBucket)[]` | Oldest first |
| `byAgent` | `({agent} & UsageBucket)[]` | `claude`, `opencode`, `agy`; biggest first |
| `byModel` | `({agent, model} & UsageBucket)[]` | The model id as the agent recorded it |
| `byRepo` | `({repo} & UsageBucket)[]` | A worktree under the bridge's dev folder (`GROVE_DEV_ROOT`, default `~/dev`) belongs to its repo; anything else is `other` |
| `byWorktree` | `({worktree, repo} & UsageBucket)[]` | `<repo>/<folder>`; the 50 biggest |
| `unpriced` | `string[]` | Models with no known price: their tokens are counted, their cost is left out of `costUsd` |
| `limits` | `object?` | Claude Code's plan limit windows as its status line last reported them: `fiveHour`, `sevenDay` and `spend`, each `{pct, resetsAt?}` (`resetsAt` in Unix seconds), and `at` (ms) when that was. Absent until the [status line](../README.md#plan-limits-in-the-chat-view) is installed and has run |
| `byAccount` | `AccountUsage[]?` | [Usage per account](#usage-per-account), only for agents used on more than one account in the window; absent when there are none |
| `error` | `string?` | Set instead of the numbers when the read failed |

`UsageBucket`: `input`, `output`, `cacheRead`, `cacheCreate` (tokens), `responses` (model responses, each counted once however many transcript lines it took), `costUsd` (an estimate, never a bill: list prices, cache writes at the 5-minute price, a subscription isn't billed per token). The cache hit rate is `cacheRead / (input + cacheRead + cacheCreate)`; a client works it out from the counts.

#### Usage per account

An agent's sign-in can be the person's own or one of grove's `config.json` [`accounts`](../README.md#ai-subscription-accounts) with a state folder of its own. A count belongs to the account whose folder it was read from; an account that shares the person's own folder (a command account with no `state`) can't be told apart and counts as the own one. An account removed from the configuration, or whose folder is gone, keeps its counts.

`byAccount` is sent **only for an agent used on more than one account in the window**. With one plan per agent the message is as it would be without this field. `byAccount` then holds one `AccountUsage` for **every** account of each such agent that was used in the window, so that agent's entries add up to its row in `byAgent`. An agent that isn't listed was used on one account, which the message doesn't name. `total`, `byAgent` and every other field count all accounts together, as before.

`AccountUsage` is a `UsageBucket` for the whole window (its six fields, beside the ones below), plus:

| Field | Type | Meaning |
| --- | --- | --- |
| `agent` | `string` | `claude`, `agy`, `opencode` |
| `account` | `string` | The key, with `agent`: the account's name in `config.json`, or `default` for the agent's own sign-in |
| `name` | `string` | What to show: `Default` for the own sign-in, else the account's name |
| `today` | `UsageBucket` | The UTC day today on this account (all zeros when unused today) |
| `limits` | `object?` | That account's plan limit windows, where known: `at` (ms, when they were reported; they are as old as that) and `windows`, a list of `{id: string, pct: number (0 to 100, used), resetsAt?: number (Unix seconds), usedUsd?, limitUsd?, period?}`. For `claude` the ids are `fiveHour`, `sevenDay` and `spend` (the last three fields are `spend`'s); for `agy` they are agy's quota bucket ids, such as `gemini-weekly`, shown as they are |

The entries are ordered by `agent`, then by tokens, biggest first. Limits are only there when the account's agent runs grove's status line: Claude Code's `scripts/statusline.ts`, agy's `scripts/agy-statusline.ts` ([bridge README](../bridge/README.md#plan-limits-per-account)). The top-level `limits` keeps its meaning (the last Claude Code status line, whichever account that was).

```json
{
  "t": "usage",
  "id": "u2",
  "machine": "workshop",
  "at": "2026-12-13T12:00:00.000Z",
  "days": 7,
  "since": "2026-12-07",
  "today": { "input": 1500, "output": 400, "cacheRead": 90000, "cacheCreate": 0, "responses": 9, "costUsd": 0.024 },
  "total": { "input": 8000, "output": 2000, "cacheRead": 500000, "cacheCreate": 0, "responses": 50, "costUsd": 0.129 },
  "byDay": [{ "day": "2026-12-13", "input": 8000, "output": 2000, "cacheRead": 500000, "cacheCreate": 0, "responses": 50, "costUsd": 0.129 }],
  "byAgent": [{ "agent": "agy", "input": 8000, "output": 2000, "cacheRead": 500000, "cacheCreate": 0, "responses": 50, "costUsd": 0.129 }],
  "byModel": [{ "agent": "agy", "model": "gemini-4-neon", "input": 8000, "output": 2000, "cacheRead": 500000, "cacheCreate": 0, "responses": 50, "costUsd": 0.129 }],
  "byRepo": [{ "repo": "app", "input": 8000, "output": 2000, "cacheRead": 500000, "cacheCreate": 0, "responses": 50, "costUsd": 0.129 }],
  "byWorktree": [{ "repo": "app", "worktree": "app/GH-12-Widget", "input": 8000, "output": 2000, "cacheRead": 500000, "cacheCreate": 0, "responses": 50, "costUsd": 0.129 }],
  "unpriced": [],
  "byAccount": [
    {
      "agent": "agy",
      "account": "work",
      "name": "work",
      "input": 5000,
      "output": 1500,
      "cacheRead": 300000,
      "cacheCreate": 0,
      "responses": 30,
      "costUsd": 0.0825,
      "today": { "input": 0, "output": 0, "cacheRead": 0, "cacheCreate": 0, "responses": 0, "costUsd": 0 },
      "limits": { "at": 1795990000000, "windows": [{ "id": "gemini-weekly", "pct": 6.2, "resetsAt": 1796400000 }] }
    },
    {
      "agent": "agy",
      "account": "default",
      "name": "Default",
      "input": 3000,
      "output": 500,
      "cacheRead": 200000,
      "cacheCreate": 0,
      "responses": 20,
      "costUsd": 0.0465,
      "today": { "input": 1500, "output": 400, "cacheRead": 90000, "cacheCreate": 0, "responses": 9, "costUsd": 0.024 }
    }
  ]
}
```

**Several bridges.** Add `byAccount` entries with the same `agent` and `account` (and their `today`), and keep the `limits` with the latest `at`: it is one account. A machine that used an agent on one account only doesn't split it, so across machines an agent's entries can add up to less than its `byAgent` row; show the rest as not split, not as `default`. The Python client's `merge_usage` does this.

## Extensions

A bridge's core is everything above and below this section but [Notifications](#notifications), [Secrets](#secrets), [Schedules](#schedules), [Previews](#previews), [MCP](#mcp), [Turn diffs](#turn-diffs), [Share links](#share-links) and [Feedback](#feedback): the Grove host API any client uses. Optional parts plug in as **extensions** (`bridge/extension.ts`); each one adds messages, and the bridge lists the ones it runs in `bridge.extensions`. A bridge without an extension answers its messages with `error` `unknown message <t>`, as for any type it doesn't know. An extension can't change a core message.

| Extension | Messages | On |
| --- | --- | --- |
| `mobile` | [Notifications](#notifications): `notify.*`, `notices.*`, and `notices` back; [agent messages](#agent-messages) on a local socket | unless the bridge runs with `GM_MOBILE=0` |
| `secrets` | [Secrets](#secrets): `secrets.*`, and `secrets.pending` back | unless the bridge runs with `GM_SECRETS=off` |
| `schedules` | [Schedules](#schedules): `schedules.*`, and `schedules`, `schedules.runs` back | unless the bridge runs with `GM_SCHEDULES=off` |
| `preview` | [Previews](#previews): `preview.*`, and `preview.ports`, `preview` back; a listener of its own | only when the bridge runs with `GM_PREVIEW=1` |
| `mcp` | [MCP](#mcp): no WebSocket messages; the HTTP endpoint `/mcp` | unless the bridge runs with `GM_MCP=off` |
| `diff` | [Turn diffs](#turn-diffs): `diff.get`, and `diff` back | unless the bridge runs with `GM_DIFF=off` |
| `review` | [The review webhook](#post-reviewwebhook): no WebSocket messages; the HTTP endpoint `/review/webhook` | only when the bridge runs with `GM_REVIEW_WEBHOOK_SECRET` set |
| `share` | [Share links](#share-links): `share.*`, and `share.prompt`, `share.draft`, `share.link`, `share.links` back; the pages `/share/prompt` and `/share/watch` | unless the bridge runs with `GM_SHARE=off`; watch links only with `GM_SHARE_WATCH=on` |
| `feedback` | [Feedback](#feedback): `feedback.*`, and `feedback.status`, `feedback.sent` back | unless the bridge runs with `GM_FEEDBACK=off` |

## Notifications

*The `mobile` extension.* The moments that need you, told with the app closed: an agent waiting on you or finished, a PR of yours approved, sent back, failing checks or merged, a new review request, and what an agent or script tells you itself ([agent messages](#agent-messages)). The bridge works out what changed (`bridge/mobile/notify.ts`) and delivers each batch two ways: to every **subscription** (a device the bridge reaches with the app closed: Web Push today) that its switches let through, and to every connection that **listens** (`notices.watch`). The bridge only reads in the background while one of the two exists ([README](../README.md#notifications) has the rules and the cost).

A device has one subscription, identified by its delivery and target (for Web Push, the browser's endpoint). A subscription belongs to the login that made it: `notify.prefs`, `notify.unsubscribe` and `notify.test` refuse another login's (any, with `GM_ALLOW_LOCAL=1`). A target is never sent back to a client.

`Subscription`:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | What the other `notify.*` messages call `sub` |
| `delivery` | `string` | How the bridge reaches the device: `webpush`, `unifiedpush` for the Android app without Google services, or `fcm` for the native Android app when the bridge has a Firebase key or a push relay |
| `label` | `string` | What the device called itself (`Android · Chrome`) |
| `prefs` | `Prefs` | Its switches |
| `created` | `number` | When it subscribed (ms) |

`Prefs`:

| Field | Type | Meaning |
| --- | --- | --- |
| `kinds` | `{waiting, finished, pr, review, agent: boolean}` | Which kinds it gets; all `true` by default. A subscription made before a kind existed has it on |
| `groves` | `{[grove id]: boolean}` | Groves it doesn't hear from are `false`; a grove not listed is on, and a notice of no grove (`grove: ""`) always passes. Given in `notify.prefs`, it replaces the whole list. Default `{}` |
| `worktrees` | `{[repo/folder]: boolean}` | Worktrees whose agent messages it doesn't get are `false`; one not listed is on, and so is a message from no worktree. Given in `notify.prefs`, it replaces the whole list. Default `{}` |
| `quietHours` | `{from: number, to: number, tz: string} \| null` | A stretch of each day with nothing sent: minutes since midnight (`to` before `from` runs past midnight) on the clock of `tz`, an IANA zone, the device's own (the bridge's clock may be in another). Judged by when each notice was seen, so what came during them isn't sent when they end. `from` = `to` is off; an invalid one is ignored. Default `null` |
| `quiet` | `boolean` | Nothing for now. A device on Quiet costs no reads |
| `group` | `boolean?` | Group routine notices. The first goes at once; further ones within 5 minutes of the device's last push are held and go together when the 5 minutes end. Never held: `waiting`, and agent messages of priority `high` or `urgent`, whose push takes everything held along. What is held survives a bridge restart, and is judged again (switches, quiet hours) as it goes. Absent (until a client sets it): off, every batch at once |

A bridge older than these fields ignores them and sends `kinds` and `quiet` only (and one older than agent messages has no `kinds.agent` or `worktrees`); a client reads what is there.

`Notice`, one change:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | Unique to this notice |
| `kind` | `"waiting" \| "finished" \| "pr" \| "review" \| "agent"` | Which switch it falls under. A client that doesn't know a kind shows the notice plainly or skips it |
| `what` | `string` | `waiting`, `finished`, `approved`, `changes requested`, `checks failing`, `merged`, `review requested`; `message` for an agent message |
| `grove`, `groveName` | `string` | The grove it came from and its name (`""` for a pane of the bridge's own herdr no grove claims) |
| `title` | `string` | Short, without the grove: `PR approved: acme-web #88` |
| `body` | `string` | A line more: the PR's title, the agent and its pane's title |
| `tag` | `string` | Notices about the same thing share a tag (`agent:herdr:<pane>`, `pr:<url>`, `msg:<machine>:<worktree>:<tag>`): show a newer one in place of an older one |
| `pane` | `string?` | The pane to open, keyed as `session` keys it (`w1:p1`, `wsl/w1:p1`) |
| `url` | `string?` | The web page to open (the PR, or an agent message's link) |
| `at` | `number` | When it was seen (ms) |
| `priority` | `"low" \| "default" \| "high" \| "urgent"`? | Agent messages only: how urgent the sender says it is; a device maps it to how loudly it shows |
| `machine`, `worktree`, `agent` | `string?` | Agent messages only: the bridge name of the machine it was sent on, the sender's worktree (`<repo>/<folder>`, `""` outside one) and the agent in its pane (`""` for a script) |

### `notify.get` (to the bridge)

What a client needs to subscribe, and this device's subscription if it has one. `id`; `delivery?: string` and `target?: any` (the device's target, to look its subscription up).

Answered by `ok` with `kinds: string[]` (`["waiting", "finished", "pr", "review", "agent"]`), `deliveries: {webpush: {publicKey: string}, unifiedpush: {}, fcm?: {project: string, relay?: true}}` (`unifiedpush`: listed on the edge channel (or with `GM_UNIFIEDPUSH=on`) and not on stable (or with `GM_UNIFIEDPUSH=off`); it needs no key on the bridge; `webpush`: the bridge's VAPID public key, base64url, for `PushManager.subscribe`'s `applicationServerKey`, made the first time it is asked for; `fcm`: only when the bridge has a Firebase key (`project` is its Firebase project) or sends through a stateless push relay (`project: "relay"`, `relay: true`; the default unless `GM_FCM_RELAY_URL` is `off`); a key wins over the relay), and `subscription: Subscription | null`.

### `notify.subscribe` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed |
| `delivery` | `string` | `webpush`, `unifiedpush`, or `fcm` (only when `notify.get` lists it under `deliveries`) |
| `target` | `{endpoint: string, keys: {p256dh: string, auth: string}}`, `{endpoint: string}` or `{token: string}` | For `webpush`, the browser's push subscription (`PushSubscription.toJSON()`): an `https` endpoint and its two keys. For `unifiedpush`, the endpoint URL the user's distributor (ntfy, Sunup, ...) gave the app: `https` only, and not loopback, private or link-local. For `fcm`, the token Firebase gave the app |
| `label` | `string?` | What to call the device (up to 60 characters) |
| `prefs` | `Prefs?` | Its switches; only the fields given are set, the rest are defaults |

A `unifiedpush` wake-up is one `POST` to the endpoint with the same data as an `fcm` push, as a JSON object of strings (no words); a `404` or `410` from the distributor removes the subscription. An `fcm` push is a data message (high priority; normal when it holds only agent messages of priority `low`) with only `sub` (the subscription's `id`, so an app paired with several bridges asks only the one that sent it; a custom relay that refuses the field is sent the push without it, so ask every bridge when it is missing or unknown), `count` (how many notices), `tag` (what kind of thing: `agent` or `pr` for the reads' notices, `msg` for agent messages), `open` (a path in the app, for a pane), `kind` (the notices' kind, when they are all one) and `priority` (the highest of the agent messages in it, when there are any), as strings: Firebase's servers (and a relay, which only forwards it with the token) can read it, so it has no titles or words, and the app asks the bridge for the rest. The same target again updates its subscription instead of adding one. Answered by `ok` with `subscription: Subscription`, or `error` (`This bridge can't deliver by <delivery>.`, `That isn't a subscription this bridge can send to.`). A bridge that doesn't list `unifiedpush` answers a `unifiedpush` subscribe with the first error; a `unifiedpush` subscription made earlier is kept, not sent to, and logged once.

### `notify.prefs` (to the bridge)

`id`, `sub: string`, `prefs: Prefs` (only the fields given change). Answered by `ok` with `subscription`, or `error` `That device isn't subscribed.`

### `notify.unsubscribe` (to the bridge)

`id`, `sub: string`. Answered by `ok`, also for a subscription that was already gone.

### `notify.test` (to the bridge)

`id`, `sub: string`. Sends that device a test notification now, whatever its switches say. Answered by `ok` once the push service took it, or `error` with the reason (`That device isn't subscribed.`, the push service's answer; a device the push service says is gone is unsubscribed).

### `notices.watch` (to the bridge)

`since?: number` (ms), `sub?: string`, `live?: boolean`. Every batch of notices goes to this connection as `notices` until `notices.unwatch` or the connection closes, whatever any subscription's switches say. While any connection listens, the bridge reads in the background as for a subscription.

With `sub` (a subscription of this login), only what that subscription's switches let through, as they are when each batch comes; a batch with nothing left isn't sent. This is how an app woken by a push asks, so it shows what the push was for and nothing its switches keep out. An unknown or another login's `sub` is ignored: everything, as without it.

With `live: true` and `sub`, the connection says the app is on screen: while it is open the bridge doesn't also push to that subscription, and what was held for it (see `group`) comes over this connection. If the connection ends (or is unwatched) within 45 s of a notice sent that way, the bridge pushes that notice after all. So that a dead connection is found in time, the bridge sends a WebSocket ping after each notice and drops the connection if nothing comes back within 30 s. A client sends `live` only from its on-screen connection, never from the short one a push opens. A bridge older than this ignores it and keeps pushing.

With `since`, the notices the bridge sent after that time come first, in one `notices` event (the last 50 of the last hour, and the agent messages it keeps: see [`notices.history`](#noticeshistory-to-the-bridge); none if there are none). This is for an app woken by a push: the push has no words, so the app connects, asks with the time it last saw (or a minute ago), and shows what comes back.

### `notices.unwatch` (to the bridge)

No fields. Stops `notices`.

### `notices.history` (to the bridge)

`id`, `kind?: string` (only this kind, like `agent`), `before?: number` (ms: only notices seen before it, to page back), `limit?: number` (1 to 200, default 50). Answered by `ok` with `notices: Notice[]`, oldest first: the last `limit` of what the bridge keeps. It keeps the notices of the last hour (as for `since`) and agent messages for 7 days (the last 200, in `GM_NOTIFY_DIR/messages.json`, so a restart keeps them): the app's list of agent messages reads it. Not filtered by any subscription's switches.

### `notify.forward` (to the bridge)

`id`, `notice: Notice` (an agent message). What one bridge sends another to pass an agent message on ([forwarding](#agent-messages)): the receiving bridge tells it to its own devices and listeners like one sent on its own socket, and never forwards it again. Only the fields an agent message carries are taken (`id`, `title`, `body`, `priority`, `url`, `tag`, `machine`, `worktree`, `agent`, `at`), each checked as on the socket; there is no `pane` (a pane of another machine means nothing here) and no grove. Its id is kept, so the same message arriving twice (from two bridges, or again) is told once. The same limits apply as on the socket. Answered by `ok` with `duplicate: boolean`, or `error` (`Only agent messages are forwarded.`, a field that isn't right, `Too many messages: try again in N s.`).

### `notices` (from the bridge)

`notices: Notice[]`: the changes seen together (within 1.5 s of each other), in the order seen. A client that shows them itself collapses several into one as it likes; the Web Push payload below is the bridge's own collapse.

**The Web Push payload.** What a subscription gets is one notification per batch, as JSON: `{title: string, body: string, tag: string, open: string, count: number, kind?: string, priority?: string}` (`kind` when every notice in it is one kind; `priority` the highest of the agent messages in it, when there are any). One notice is shown as it is; several become `N updates` with up to four of their titles in `body`. With several groves each title starts with its grove (`WSL · Waiting on you: ...`). `open` is a path in the app (`/?pane=<pane key>`, or `/` for several) or a PR's URL; `count` is how many notices it stands for. The web app's service worker shows it, and a tap opens `open`.

### Agent messages

An agent or a script tells the user something itself (`grove notify "<title>" ["<body>"]`: a long task finished, it needs your input, a result), and the bridge pushes it to devices as a notice of kind `agent`, through the same subscriptions, switches, batching and `notices` event as every other notice. Nothing else needs it: no account or service beyond the bridge's own push, and if it fails, nothing else does.

**The socket.** A process sends one JSON line on a Unix socket on the bridge's machine (`GM_NOTIFY_SOCKET`; by default `$XDG_RUNTIME_DIR/grove-bridge/notify.sock`, beside the secrets socket, else `notify.sock` in `GM_NOTIFY_DIR`) and gets one line back. It is guarded like the [secrets socket](#secrets): `0600` in a `0700` folder, the `pid` must be a process of this machine's user, and its working directory is read from `/proc`, not taken from the message (on Windows the message's `cwd`). The bridge finds the worktree, the agent and the pane from the herdr pane whose directory holds the process. `GM_AGENT_NOTIFY=off` turns the socket off; the rest of the extension runs as before.

**The loopback listener (Windows).** Python on Windows has no Unix sockets, so there (and with `GM_LOOPBACK=on`; `off` disables it) the bridge also takes the same lines on `127.0.0.1`, on a free port of its own that `tailscale serve` is never pointed at. `<socket path>.tcp` holds `{"port", "token", "pid"}` and is readable by this user only (`0600`; on Windows the inherited ACL is removed and only this user is granted). Anyone on the machine can connect to a loopback port and a stale file can name a port something else took, so nothing trusts the other side's word and the token is never sent. One line in, one out, on a new connection each time:

```
-> {"op":"hello","cn":"<hex nonce, 8-64>"}   <- {"ok":true,"sn":"<hex>","proof":"<hex HMAC-SHA256(token, "server\ncn\nsn")>"}
-> {"sn":"<sn>","req":"<the request line, as a string>","mac":"<hex HMAC-SHA256(token, "client\nsn\nreq")>"}   <- the request's answer
```

The client checks `proof` before it sends `req`. A challenge (`sn`) works once, for 10 seconds; any other line is answered `{"ok":false,"error":"Not authorized..."}` and never handled. A bridge without the listener has no `.tcp` file, and the client says so and to restart the bridge.

A request may add `"sign":true`. Every line answered is then `{"rep":"<the answer line, as a string>","mac":"<hex HMAC-SHA256(token, "reply\nsn\nrep")>"}`, the `{"pending":true,...}` line of a secrets ask included, and the client believes nothing that is not signed. `grove secret` and `grove approve` always ask for it, because a forged answer would be a secret or an approval; the agent-message client does not need it (nothing in an answer there is acted on) and an older client simply never sends it.

```
-> {"op":"notify","title":"Tests pass","body":"42 of 42","priority":"high","link":"https://example.test/run/1","tag":"ci","pid":1234,"cwd":"/path"}
<- {"ok":true,"id":"msg:...","devices":1}
<- {"ok":true,"id":"msg:...","duplicate":true,"devices":1}
<- {"ok":false,"error":"Too many messages: try again in 25 s.","retryAfter":25}
-> {"op":"ping"}
<- {"ok":true,"machine":"desk","devices":1}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `title` | `string` | Needed; one line, up to 120 characters (longer is cut) |
| `body` | `string?` | Up to 1000 characters, newlines kept; a push shows the first 240 |
| `priority` | `string?` | `low`, `default` (the default), `high` or `urgent` |
| `link` | `string?` | An `http` or `https` URL, the notice's `url` |
| `tag` | `string?` | 1-64 letters, digits, `.`, `_`, `:` or `-`: a newer message with the same tag from the same worktree replaces the older one on a device (its notice's `tag` is `msg:<machine>:<worktree>:<tag>`) |
| `pid` | `number` | The sending process |

The answer comes as soon as the message is taken, not when it has been delivered: a sender never waits on a push service. `devices` is how many subscriptions its switches let it through to now (0: no phone will get it, which a sender may say); `ping` answers this bridge's name and how many subscriptions take agent messages. A tap opens the sender's pane (its worktree's chat), else the link.

**Limits.** Each worktree on each machine may send 5 at once and then one each 30 s; the bridge as a whole 20 at once, then one each 6 s. Past a limit the message is refused with `retryAfter` (seconds). The same message (same sender, title, body, link, tag and priority) within 10 minutes is told once: answered `duplicate: true` with the first one's id, and it doesn't count against a limit.

**Forwarding.** `GM_NOTIFY_FORWARD` lists linked bridges, comma-separated (`wss://host/ws`, an `https://` address or a bare `host[:port]`, both meaning `wss://<it>/ws`). Each agent message sent on this bridge's socket is also sent to each of them as [`notify.forward`](#notifyforward-to-the-bridge), over a short WebSocket like any client's (through `tailscale serve`, as this machine's login: the other bridge's `GM_ALLOW_USERS` must let it in). This is for a machine whose phone is subscribed on another bridge (or whose bridge has no Firebase key). A forwarded message keeps its id and tag, is never forwarded again (two bridges that list each other don't loop), and a phone subscribed on both shows it once (the same tag replaces). A failed forward is logged and dropped.

## Secrets

*The `secrets` extension.* Agents need API keys and passwords mid-task. Instead of asking in chat (where a secret lands in a transcript), an agent asks the bridge and the value reaches the asking process alone, by one of two sources:

- **Typed input** (the default): the user types or pastes the value on a paired phone, which seals it to the one process that asked. The bridge relays ciphertext it cannot open. Nothing stores the value: not the bridge, not the phone.
- **1Password** (off unless `GM_SECRETS_OP=on`): a phone approves, and the bridge reads the value with a service account limited to one vault (`GM_SECRETS_VAULT`, default `Grove`), through the `op` CLI. With it off, `read` is answered with an error at once.

**The request socket.** (On Windows, where Python has no Unix sockets, the same lines go to the [loopback listener](#agent-messages) of its own, `secrets.sock.tcp`, with its own token and signed answers; it exists only where its token file could be limited to the user.) An agent's process asks on a Unix socket on the bridge's machine (`GM_SECRETS_SOCKET`; by default `$XDG_RUNTIME_DIR/grove-bridge/secrets.sock`), one JSON line in and one out, the answer held until the phone has answered: `{"op":"read","ref":"op://Grove/item/field","reason":"why","pid":1234,"cwd":"/path"}`, answered `{"ok":true,"value":"..."}` or `{"ok":false,"error":"..."}`. The socket is `0600` in a `0700` folder, so only this machine's user reaches it (on Windows, which has Unix sockets but no mode bits, the folder under the user's profile is the guard, and with no `/proc` the message's own `cwd` is used); the `pid` must be a process of that user, and its working directory and command line are read from `/proc`, not taken from the message. The bridge finds the worktree (`<repo>/<folder>`) and the agent from the herdr pane whose directory holds the process. When several agent panes share that directory, it is the one running the process (herdr's pane pids against the process's parents in `/proc`), else the first. The worktree is named only when grove's board lists a worktree holding that directory, so an agent started in the dev root names none. A request waits 2 minutes; no answer is a denial. A process that goes away takes its request with it. `{"op":"pair"}` answers a one-time pairing code (5 minutes) for `secrets.register`. An `ask` that carries `"link": true` is first answered with one line, `{"pending":true,"id":"<request id>","url":"https://<the bridge>/secret/<request id>"}` (`url` only when the bridge knows its address: `GM_PUBLIC_URL`, `tailscale serve`'s name, or the machine's tailnet name), and then with the answer as before; a client that doesn't send `link` sees one line, as it always did. `{"op":"pair-browser"}` answers a one-time code (5 minutes, the same kind as `pair`) with `url` of the page that registers a passkey; `{"op":"pending"}` answers `{"ok":true,"requests":[{"id","name","label","worktree","agent","expires","url"?}]}`, the typed-input requests waiting, with no `pubkey` or value (grove tui shows them and opens the `url`); `{"op":"passkeys"}` answers `{"ok":true,"passkeys":[{"id","name","created"}]}`; `{"op":"passkey-remove","id":"<passkey id>"}` removes one (a phone's id is refused).

**Typed input.** `{"op":"ask","name":"TOKEN","label":"Deploy token","reason":"why","pid":1234,"cwd":"/path","pubkey":"<base64>"}` asks for a value to be typed, with the same peer checks as `read`. `name` is the environment variable the value is for (letters, digits, `_`; at most 64), `label` what the phone calls it (up to 60 characters, default the name), and `pubkey` the raw 32-byte **X25519** public key (base64) of a key pair the asker made for this one request. The request waits **5 minutes**. It is answered `{"ok":true,"ciphertext":"<base64>","fingerprint":"A1B2-C3D4-E5F6-0789","device":"pixel","request":"<id>","nonce":"<nonce>"}` (`request` and `nonce` are the request's id and nonce, which the seal binds into its key and additional data, so the asker can open the value) or `{"ok":false,"error":"..."}` (denied, no answer in time, a bad name or key, no phone paired, cancelled).

The **fingerprint** is the first 16 hex digits of SHA-256 over the raw public key, uppercase, in four groups of four joined by `-`. The asker prints it in its own terminal and the phone shows it from the request, so the user can see the request is for the process they are looking at.

**The seal** (`grove-input-v1`). The phone makes an ephemeral X25519 key pair (`epk`), computes the shared secret with the request's `pubkey`, and derives a 32-byte key with HKDF-SHA256: salt `epk || pubkey` (64 bytes), info `grove-input-v1\n<request id>`. It seals the UTF-8 value (at most 4096 bytes) with AES-256-GCM under a random 12-byte `iv`, with `<request id>\n<nonce>` as the additional data. The ciphertext on the wire is base64 of `epk (32) || iv (12) || encrypted value || tag (16)`. The asker, holding the private key, opens it, uses the value in memory only, and drops the key.

**Post-quantum seal** (`grove-input-v2`). Everything here is additive and opt-in on both sides; `grove-input-v1` above is unchanged and is what every phone, browser and asker that doesn't know v2 keeps using. An asker whose runtime has ML-KEM-768 (FIPS 203, from a vetted library: Python's `cryptography`) adds `pubkey` **and** `pubkey2` to its ask: `pubkey2` is the ML-KEM-768 encapsulation key (1184 bytes, base64) of the same request. The `fingerprint` is still of `pubkey` alone, so nothing a v1 phone shows changes. A phone or browser that knows v2 (a browser needs WebCrypto ML-KEM-768 and falls back to v1 without it) encapsulates to `pubkey2` (`ss2`, a 1088-byte ciphertext `ct`), makes its X25519 pair as before (`ss1`, `epk`) and derives the key with HKDF-SHA256: input key material `ss1 || ss2`, salt `epk || pubkey || pubkey2 || ct`, info `grove-input-v2\n<request id>`; AES-256-GCM and the additional data are as in v1. The ciphertext is base64 of `epk (32) || ct (1088) || iv (12) || encrypted || tag (16)`, the `secrets.provide` carries `seal: "grove-input-v2"`, the signed text begins `grove-input-v2` instead of `grove-input-v1` (the other lines are the same), and the answer to the asker repeats `seal`. A request without `pubkey2` is answered, and refused if it says `seal`, exactly as before; an answer to a request that offered `pubkey2` may still be v1 (no `seal`). The bridge checks only shape and the signature, and still can't open either box. The X25519 half stays authenticated by the fingerprint, so an active attacker who can break X25519 is not stopped by v2; v2 is what keeps a recorded ciphertext from being opened later. Test vectors: [`protocol/v1/vectors/input-v2.json`](../protocol/v1/vectors/input-v2.json), a value sealed by one implementation for every other to open (ML-KEM encapsulation is randomized, so a vector fixes the ciphertext and a reader decapsulates it).

**Provided values are signed.** `secrets.provide` counts only with the signature of a registered device over these lines, joined by `\n`: `grove-input-v1`, the request `id`, its `name`, its `nonce`, its `expires` (ms, decimal), its `fingerprint`, and the lowercase hex SHA-256 of the ciphertext's decoded bytes. The bridge checks the signature, that the request is still waiting and hasn't lapsed, and that the ciphertext is the right shape; it then hands the ciphertext on and forgets the request, so a replay, a late answer, another request's answer, or a swapped ciphertext releases nothing. A denial is a `secrets.decide` with `deny`, signed as below (its `ref` is `""`); an `approve` of an input request is refused.

**Approvals are signed.** A phone makes an Ed25519 key pair, keeps the private half, and registers the public half with `secrets.register`; the pairing code proves someone at the bridge's machine allowed it. An answer counts only if it carries the signature of a registered device over these lines, joined by `\n`: `grove-secret-v1`, the request `id`, its `ref`, its `nonce`, its `expires` (ms, as a decimal number), the `decision` (`approve` or `deny`) and the `scope` (`once` or `worktree`; `once` for a denial). A request that is unknown, already answered or lapsed, a device that isn't registered, or a signature that doesn't match is refused, so a replayed, forged or late answer releases nothing.

**Scope.** `once` releases the value for this request only. `worktree` also lets the same `ref` through for the same worktree for 30 minutes, with no new request (each use is read again from 1Password; the bridge keeps no value). A request with no worktree can't be given that scope.

**Typing at a desktop.** A request for typed input can also be answered in a browser on the same tailnet, at the `url` the asker printed. The page is served by the bridge (see [HTTP endpoints](#http-endpoints)); it loads no third-party code, a strict CSP allows only its own script and style, and nothing is cached. It shows the request as a phone does (`name`, `label`, `reason`, worktree, agent, machine, the key's `fingerprint` to compare with the terminal, the time left) and has a password-style box for the value. The value is sealed **in the browser** to the request's `pubkey` as `grove-input-v1` (WebCrypto X25519, HKDF-SHA256, AES-256-GCM: byte for byte the box above), then a **passkey** approves it: the page calls `navigator.credentials.get` with `userVerification: "required"`, `allowCredentials` the passkeys registered with this bridge, and `challenge` the SHA-256 of the same text a phone signs for `secrets.provide` (`grove-input-v1`, request id, name, nonce, expires, fingerprint, hash of the ciphertext's bytes, joined by `\n`). The page sends the ciphertext, the credential id and the assertion; the plain value never leaves the page, is not in a URL, and is not kept.

The bridge answers only if all of these hold, otherwise with one fixed message (`The passkey wasn't accepted.`) and nothing is handed over: the request is still waiting and hasn't lapsed; the credential is a registered passkey; the ciphertext is a well-formed sealed value; the client data is a `webauthn.get` whose `challenge` is this request's and whose `origin` is the address the bridge was reached at; the authenticator data is for that origin's host (the RP ID) with user presence **and** user verification; the signature counter is higher than the stored one (two zeros are accepted, as some authenticators never count); and the signature is the passkey's (ES256 or Ed25519) over the authenticator data and the client data's hash. The counter is recorded before the answer is given, so a replayed assertion is refused. The bridge then hands the ciphertext to the asker exactly as `secrets.provide` does, with an audit entry (`provided`, `note: passkey`) naming the passkey; the phone's card goes away like for any answered request. A refusal is in the audit trail with which check failed, never a value. A passkey signs these assertions only: it can't answer `secrets.decide`, approve a 1Password read or unseal the vault, and it doesn't count as a paired phone for them.

**Registering a passkey.** `grove secret pair-browser` prints a one-time code and the address `/secret/pair`. On that page the person types the code; the page asks `POST /secret/pair/begin` for a challenge, calls `navigator.credentials.create` (ES256 and Ed25519, resident key preferred, user verification required, no attestation), and sends what the browser's `getPublicKey()`, `getPublicKeyAlgorithm()` and `getAuthenticatorData()` give to `POST /secret/pair/finish`. The bridge checks the code is live and was the one the challenge was made for, the client data is a `webauthn.create` for that challenge and this origin, the authenticator data is for this RP ID with presence, verification and a credential, and the key is ES256 or Ed25519; then it spends the code and keeps the passkey as a device (`devices.json`, `kind: "passkey"`, with its credential id, SPKI public key, algorithm, name and counter). Five wrong codes in five minutes stop all guessing for that time. Passkeys are listed and removed with `secrets.passkeys` and `secrets.passkey.remove` (or `grove secret passkeys` and `grove secret unpair-browser`).

**Registering a passkey from a paired phone.** The same page also offers "Approve on my phone", with no code. `POST /secret/pair/phone` with `{name?}` (the passkey's name; the browser is taken from the `User-Agent`) opens a request of `kind` `pair` for the paired phones and answers `{id, expires, challenge, user, match}`; `409` `{"error":"No phone is paired to approve this. Use the code from the terminal."}` when no phone is paired (nothing is asked, and the code path above is untouched). **One ask at a time:** while an ask waits, or is approved and not yet used, a second is refused with `409` (`Another registration is waiting for a phone...`), never replacing the first; a denied or lapsed one frees the place. More than five asks in five minutes get `429`. Like every POST here its `Origin` must be the bridge's own. **The match code:** `match` is `XXXX-XXXX` (hex, from the SHA-256 of the `challenge`, which only the asking page holds). The page shows it with "approve only if the phone shows this same code", and the card carries it as the last line of `detail` (`Match code: XXXX-XXXX`), so it is part of the `ref` the phone signs; a person approves only the card whose code matches their own page, because the browser and passkey names are the page's own claims. The request is in `secrets.pending` and a phone answers it with `secrets.decide`, signed like any approval: `what` is `register a browser passkey`, `detail` is `Browser: <browser>`, `Passkey name: <name>` and `Match code: <match>` on three lines, `ref` is `approve:` and the lowercase hex SHA-256 of `<what>\n<detail>` (as for `kind` `approve`), and only `scope` `once` counts. The page polls `GET /secret/pair/phone/<id>` for `{state}`: `waiting`, `approved`, `denied` or `expired`. Once `approved` it makes the passkey for the `challenge` it was given and calls `POST /secret/pair/finish` with `{request: <id>, name?, credentialId, ...}` in place of `code`; the registration is checked exactly as for a code, and the approval is spent by it (it is also spent by lapsing, a deny or a newer ask). The push is a `waiting` notice titled `Browser passkey: approve on this phone` with the body `A browser asks to register a passkey (<detail on one line>)`. The audit trail records `requested`, `approved` or `denied`/`expired`/`cancelled`, then `paired` with `note: "passkey, approved on a phone"`. An older phone sees an unknown `kind` as in [approvals](#secrets) above: it can still sign the `ref`, but can't show what is approved. Nothing existing changes: `kind` gains the value `pair`, and `secrets.pending` and `secrets.decide` are otherwise as before.

**One passkey for linked machines.** *Opt-in on both bridges; without it nothing here exists (the messages answer `unknown message ...`, the routes `404`, and the socket and `secrets.passkeys` answer as before).* A passkey is bound to the address of the bridge it was registered at, so a request on a linked machine (**P**, the peer, whose agent asked) could only be answered at P's own address. With this, the bridge whose page the person uses (**L**) shows the page for P's request too, and P accepts the answer. **L** lists P in `GM_SECRETS_LINKS` (a bridge address: `host[:port]`, `https://...` or `wss://.../ws`, comma-separated); **P** lists L's origin in `GM_SECRETS_TRUST` (`https://host[:port]`, comma-separated). Both must be set. L connects to P as any client does (a WebSocket through `tailscale serve`, as this machine's login, so P's `GM_ALLOW_USERS` must let it in); there is no other port or route. L needs to know its own address (`GM_PUBLIC_URL`, `tailscale serve`'s name or the tailnet name, as for a request's link), because the passkey is bound to it; the page must be opened at that address (`409` otherwise).

**Who can talk to the trust side.** On P, `secrets.link.watch` and `secrets.link.trust` need no more than an allowed connection: any client on the tailnet login P admits (its `GM_ALLOW_USERS`) can use `secrets.link.watch` (the metadata of P's waiting typed-input requests, never a value) and queue trust cards (5 asks per 5 minutes) by naming an origin P lists. So P's `GM_ALLOW_USERS` is the control for who may reach it. A card's key is not authenticated by the link: a forged key in a trust ask is stopped only by the person comparing the match code on the card with the one L's page shows, and approving only the card that matches.

- **P trusts a passkey only after its own phone approves it.** L sends `secrets.link.trust` (the passkey's credential id, public key, algorithm and name). P opens a request of `kind` `pair` for its paired phones, `what` `trust a passkey from a linked bridge`, `detail` `Linked bridge: <origin>`, `Passkey name: <name>` and `Match code: XXXX-XXXX` on three lines (the code is `SHA-256("grove-link-match-v1\n" + credential id + "\n" + public key)`, first 8 hex digits in uppercase, as `XXXX-XXXX`; L's page shows the same code), answered like any approval: `secrets.decide`, `ref` `approve:` and the hex SHA-256 of `<what>\n<detail>`, `scope` `once`. The push is titled `Linked bridge passkey: approve on this phone`. With no phone paired nothing is asked and the ask is `denied`. The approved passkey is kept in `linked-passkeys.json` beside `devices.json` (never in it: no other check, a phone's, the vault's or a passkey of P's own origin, can see it), pinned to the origin it was approved for. P's `secrets.passkeys` lists it with its `origin`, and `secrets.passkey.remove` (or `grove secret unpair-browser` on P) removes it at once; a passkey removed on L tells P with `secrets.link.untrust`, best effort, and P's own removal is the one that counts.
- **L serves the page and forwards, and decides nothing.** `secrets.link.watch` gives L P's waiting typed-input requests as `secrets.link.pending` (`requests` as a phone sees them, with the asker's public key and fingerprint, and never a value; `credentials`, the credential ids P approved for L's origin), and again whenever they change. L's page for one is `GET /secret/link/<peer>/<id>` (the same page, `<peer>` a short hash of P's address); the browser seals the value to the asker's key and signs, with the passkey, the same challenge as for P's own page (`grove-input-v1` text over the request id, name, nonce, expiry, fingerprint and the hash of the sealed bytes, SHA-256). L passes the sealed bytes and the assertion on in `secrets.link.provide`, as they came.
- **P checks the assertion itself.** From its own waiting request and the bytes it received it recomputes the text and the challenge, then checks everything a local passkey's assertion is checked for, but against the stored record of a passkey its phone approved: the client data is a `webauthn.get` for that challenge and for **the origin P approved the passkey for** (never one the message names), the authenticator data is for that origin's host with user presence and verification, the counter, kept in P's record, moved on, and the signature is the passkey's. Any failure is the one fixed message (`The passkey wasn't accepted.`), the reason is in P's audit trail, and nothing is handed over. Success hands the ciphertext to the asker exactly as `secrets.provide` does, audit `provided` with `note: "linked passkey"`.
- **What L can't do:** change the value (the challenge covers the hash of the bytes P got), replay an assertion (the request is spent, its id, nonce and expiry are in the signed text, and the counter moves in P's record before anything awaits), answer with a passkey P's phone didn't approve, use a passkey for another origin, add a trusted passkey without P's phone, or touch a peer that doesn't list it. A passkey never answers `secrets.decide`, a `read`, an approval request, a vault request or a pairing, linked or not: only typed input is forwarded.
- **What a compromised L gets:** the metadata of P's waiting typed-input requests, and any value typed on its page, because L serves the page's script: it could seal to a key of its own. The person's check is the fingerprint on the page against the one in the terminal, as ever. That is why a peer is opted in by its own owner, and left out of `GM_SECRETS_TRUST` to stay out. It can't approve anything itself (every answer needs the person's passkey with user verification).

**On L's socket and `grove tui`:** `{"op":"pending"}` also lists P's waiting requests, each with `machine`, `linked: true` and `url` of the page on L (`https://<L>/secret/link/<peer>/<id>`), only when L knows its address and the link is up. `{"op":"passkeys"}` also lists the passkeys this bridge's phone approved for linked bridges (with `origin`), and `passkey-remove` removes one.

**Approvals** (`grove approve`). Some steps an agent might take are risky and hard to undo (booting a test kernel on real hardware, changing boot policy, writing device registers, flashing firmware) and should need a person's yes, given from anywhere. This is a request of `kind` `approve`, **additive** under this extension: it carries no value and releases nothing, and a bridge or phone that doesn't know it is unaffected.

```
-> {"op":"approve","what":"boot a test kernel","detail":"on the bench board","reason":"stage 1 bring-up","timeoutMs":600000,"link":true,"phoneOnly":true,"pid":1234,"cwd":"/path"}
<- {"pending":true,"id":"<request id>","url":"https://<the bridge>/secret/<request id>"}      (only with "link":true and without "phoneOnly":true, as for `ask`)
<- {"ok":true,"approved":true,"device":"pixel","request":"<id>"}
<- {"ok":false,"error":"Denied."}          or "Nobody approved it in time."  or  "No phone is paired to approve on this bridge."
```

`what` is one line (control characters become spaces; needed), `detail` more for the card. Text is never cut: a `what` over 120 characters or a `detail` over 600 is refused (`ok: false`, nothing is asked of a phone), so an approval always covers exactly what the card shows. `detail` keeps its newlines, `reason` as for any request. `timeoutMs` is how long to wait: 10 seconds to 1 hour, default 10 minutes (`grove approve --timeout`). The same peer checks apply as for `read`, so the card shows the worktree, agent, command and machine the bridge found, not what the message says.

The request is in `secrets.pending` with `kind` `approve`, `what` and `detail` (and the usual `id`, `reason`, `nonce`, `expires`, `machine`, `worktree`, `agent`, `command`). Its `ref` is `approve:` and the lowercase hex SHA-256 of `<what>\n<detail>` (exactly the two strings the request carries, joined by one newline), so the signed text below covers what the card shows: a phone **should** recompute it and refuse to sign if it differs. A phone answers with `secrets.decide`, signed exactly as for a 1Password read (`grove-secret-v1`, id, `ref`, nonce, expires, decision, scope), with `scope` `once` (an approval with another scope is refused: nothing about an approval is remembered per worktree). `approve` answers the asker `approved: true` with the device's id; `deny` answers `Denied.`; no answer in time is `Nobody approved it in time.`; a process that goes away takes its request with it. Nothing is read from 1Password or the vault for an approval.

The desktop page answers it too, unless the request has `phoneOnly: true`: `GET /secret/<request id>/info` for an approval answers `{kind: "approve", id, what, detail, reason, worktree, agent, machine, nonce, expires, challenge, credentials}` (no key, no value), where `challenge` is the SHA-256 of that same signed text with `decision` `approve` and `scope` `once` (base64url), and `POST /secret/<request id>/approve` takes `{credentialId, authenticatorData, clientDataJSON, signature}` of a passkey assertion over that challenge, checked exactly like a typed value's (same origin, RP ID, user verification, counter, one fixed refusal message). A passkey can approve a request of this kind only; it still can't answer `secrets.decide`. With `phoneOnly: true`, no desktop link is emitted, `GET /secret/<request id>/info` answers `404`, `POST /secret/<request id>/approve` is refused, and at least one paired phone is required (a passkey alone returns `No phone is paired to approve on this bridge.`).

The push for it is a `waiting` notice like any request (`what: "secret requested"`), with the title `Approval requested: <worktree>` and the body `<agent> asks to <what>`. The audit trail records `requested`, then `approved` (with the `device`, and `note: "passkey"` for a desktop approval), `denied`, `expired` or `cancelled`, each with `what`, `detail`, the `ref` the device signed, the worktree, agent and command: who approved exactly what, and when. Never a value, because there is none.

**What an older phone does.** It sees an unknown `kind`'s request as a request for a reference (`ref` `approve:...`) and, if it signs it, the approval is valid and the asker proceeds; it just can't show what is being approved. A phone that knows the kind shows `what`, `detail`, `reason`, worktree, agent and machine, and recomputes `ref` before it signs.

**What is and isn't sent.** Paired devices and listening clients are told of a request with the machine, worktree, agent, `ref` (or the input's `name`, `label`, `pubkey` and `fingerprint`) and (to clients, not to push services) the agent's reason: never a value. Push notifications reach phones as a `waiting` notice (`what: "secret requested"`) with the worktree, agent and `ref` (or `a value for <name>`). The value goes back over the socket to the waiting process and nowhere else: not to a phone, not to a log, not to the audit trail, and it is not kept (for typed input the bridge never has it: only ciphertext). The audit trail (`audit.log` in `GM_SECRETS_DIR`, one JSON line per event) holds who asked, what (the `ref` or the `name`), the decision (`approved`, `provided`, `denied`) and which device, never a value.

**What this does not protect against:** a process running as the same user on that machine, which could read the child's environment (or the token file), as the socket trusts the machine's user. Typed input keeps the value out of transcripts, the bridge and its logs; it does not isolate a hostile process of the same user. `GM_SECRETS=off` is the kill switch: the extension isn't loaded, there is no socket, and the messages below are unknown.

**Files as secrets.** A secret can be a file (a GitHub App's `.pem` key, a service-account JSON, a `.p12`, an SSH key). Everything below is additive: a request, phone or asker that doesn't use it behaves exactly as before, and a text value is still UTF-8 of at most 4096 bytes.

- **The capability.** A bridge that takes files says `files: true` in `secrets.pending` and in `vault.status` (the places a phone already reads). A phone shows its file picker only for a bridge that says so; a bridge without it gets a UTF-8 text file of at most 4096 bytes as an ordinary text value, which every bridge takes.
- **A file value.** `secrets.provide` (and the browser's `POST /secret/<id>/provide`, and a linked bridge's) may carry `kind: "file"` and `filename: string` next to `ciphertext`. `filename` is a base name only: 1 to 255 bytes of UTF-8, no `/`, `\` or control characters, not `.` or `..`. It is shown to the person and never used as a path. Without `kind` the value is text, as before. `kind` with any other value, or `filename` without `kind: "file"`, is refused.
- **The seal.** The same `grove-input-v1` box; the sealed bytes are the file's raw bytes, **1 to 5242880 bytes (5 MiB)** (a text value is at most 4096). The ciphertext on the wire is therefore at most 32 + 12 + 5242880 + 16 bytes before base64 (and 1088 more for `grove-input-v2`). The bridge refuses a bigger one with `The ciphertext isn't a sealed file (... a file of at most 5 MiB).`. The vault's limit is its own, below.
- **The limits are told.** A bridge that says `files: true` also says `fileMax: number` (bytes) in `secrets.pending`: the most a one-off file may be. A phone sends no file bigger than the `fileMax` it was told; with `files: true` and no `fileMax` (a bridge from before the limit was told) it keeps to 65536, and a bridge that doesn't say `files: true` takes no file. A newer bridge still takes the 64 KiB files an older phone sends. The desktop page's `POST /secret/<id>/provide` takes a body only as large as that limit needs (about 7 MiB: base64, the hybrid key, the assertion); a bigger one is refused while it is read, not after, with `413` and `{"error":"That is bigger than this bridge takes (5 MiB for a file)."}`, and at most two such bodies are read at once (a third gets `429` and `{"error":"This bridge is taking other large answers: try again in a moment."}`). The pages check a picked file's size before reading it, and show these two messages as they are; every other refusal of a passkey answer stays one fixed line. The answer to `ask` and `vault-read` on the local socket is one line of up to about 7 MB for such a file; the bridge writes it as the reader takes it and closes after the last byte.
- **The vault's limit is its own.** `vault.status` says `vaultFileMax` (5242880) for what the vault remembers, as `secrets.pending` says `fileMax` for a one-off file; a phone uses the one that belongs to what it is doing, and 65536 for either when it is not told. It was measured, not assumed: the vault's own build (PebbleDB, KV v2, the shipped config) stores and reads back a file of 8 MiB (base64 in a request of about 11 MB; the server's request limit is 32 MiB) with no limit hit, in under a second on a Raspberry Pi, so 5 MiB leaves room. The bridge still keeps its own: a `vault.unseal` that carries both a value and a waiting input (`together`) is two sealed files, about 14 MB, inside the 16 MiB a WebSocket message may be.
- **The signature.** For a file the signed text is the lines above plus two more: `file` and the `filename`, joined by `\n` like the rest (`grove-input-v1`, id, name, nonce, expires, fingerprint, hash, `file`, `<filename>`). A text value's signed text is unchanged. So a relay can't turn a text into a file, or rename one.
- **What the asker is told.** The answer to `ask` carries `"kind":"file","filename":"<name>"` next to `ciphertext`; the asker opens the box to the file's exact bytes.
- **What the asker may want.** `{"op":"ask", ..., "want":"file"}` says the asker wants a file; the request in `secrets.pending` has `want: "file"` and a phone leads with "Choose file" rather than the secure field. It is a hint: a phone may still send text, and the asker takes either.
- **Nothing leaks.** The bridge relays only ciphertext for typed input, and a file's bytes and its name are in no log, audit line, error, notice or push.

Test vectors: [`protocol/v1/vectors/secret-file.json`](../protocol/v1/vectors/secret-file.json) holds a binary file sealed to a made-up asker key, with its hash, the exact signed text and the Ed25519 signature, from made-up keys. `test/secret-file.test.ts` checks the bridge and the vector agree byte for byte.

A request with a `ref` outside the vault, a malformed `ref`, no phone paired, or no token for 1Password is answered with an error at once.

`PendingRequest`:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `string` | What `secrets.decide` and `secrets.provide` call `request` |
| `kind` | `"read" \| "input" \| "vault" \| "approve" \| "pair"?` | `read`: a 1Password reference to approve; `input`: a value to type; `vault`: an unseal of [the vault](#the-vault); `approve`: a yes before a risky step; `pair`: a browser asks to register a passkey. Absent from an older bridge: `read` |
| `ref` | `string` | The 1Password reference asked for (`op://Grove/item/field`); `""` for `input` |
| `name`, `label` | `string?` | `input` only: the environment variable and what to call it on the phone |
| `pubkey`, `fingerprint` | `string?` | `input` only: the asker's X25519 public key (base64) to seal to, and its fingerprint |
| `pubkey2` | `string?` | `input` only, optional: the asker's ML-KEM-768 encapsulation key (base64) for [`grove-input-v2`](#secrets); absent for an asker that doesn't know it |
| `want` | `"file"?` | `input` only: the asker asked for a file ([files as secrets](#secrets)); a phone leads with its file picker. A hint, never a requirement |
| `op`, `vaultKey` | `string?` | `vault` only: what is asked, and the bridge's one-time X25519 public key (base64) to seal to; its fingerprint is in `fingerprint`, and `name` may name the secret. `op` `enroll` is a desktop browser's ask ([below](#the-vault-from-a-desktop-browser)): there `vaultKey` is not what the phone seals to |
| `vaultKey2`, `recipient2` | `string?` | `vault` only, optional: the request's one-time ML-KEM-768 encapsulation key (base64), and for `enroll` the browser's, for [`grove-vault-v2`](#secrets) |
| `recipient` | `string?` | `vault` `enroll` only: the browser's one-time X25519 public key (base64) the phone seals the unseal key to. `detail` names the browser and the passkey and nothing that vouches for the key: the phone derives the [match code](#the-vault-from-a-desktop-browser) from `recipient` itself |
| `phoneOnly` | `true?` | `approve` only: only a paired phone may approve; desktop passkeys are refused and no desktop link is offered |
| `reason` | `string` | Why, in the agent's words (up to 300 characters) |
| `nonce` | `string` | Signed back, so an answer is good for this request only |
| `expires` | `number` | When it lapses (ms) |
| `machine` | `string` | The bridge's name |
| `worktree` | `string` | `<repo>/<folder>` of the asking process (`""` when unknown) |
| `agent`, `command` | `string` | The agent in that pane, and the process's command line |

### `secrets.register` (to the bridge)

`id`, `code: string` (from `{"op":"pair"}` on the socket), `device: string` (1-64 letters, digits, `-`, `_`), `name?: string`, `publicKey: string` (the raw 32-byte Ed25519 key, base64). Answered by `ok`, or `error` (`That pairing code isn't valid...`, `That device id is already registered.`). A code works once.

### `secrets.watch` (to the bridge)

`id`. Sends this connection `secrets.pending` now and whenever the requests waiting change, until `secrets.unwatch` or the connection closes. Answered by `ok`.

### `secrets.unwatch` (to the bridge)

`id`. Stops `secrets.pending`. Answered by `ok`.

### `secrets.pending` (from the bridge)

`requests: PendingRequest[]`: every request waiting for an answer (empty when none). `files?: true`: the bridge takes [files as secrets](#secrets) (`kind: "file"` on `secrets.provide`). `fileMax?: number`: with `files`, the most bytes a one-off file may be (5242880); absent, 65536.

### `secrets.decide` (to the bridge)

`id`, `request: string`, `device: string`, `decision: "approve" | "deny"`, `scope?: "once" | "worktree"` (default `once`), `signature: string` (base64 Ed25519 over the lines above). Answered by `ok` once the answer was taken (for an approval, once the value was handed over or its read failed: the asking process learns which), or `error` with the reason (`That request isn't waiting...`, `That request has lapsed.`, `The signature doesn't match this request.`, for a deny `That deny's signature is missing or doesn't fit this request, so the request is still waiting. Deny it again from the card.`).

### `secrets.provide` (to the bridge)

`id`, `request: string`, `device: string`, `ciphertext: string` (the sealed value, [above](#secrets)), `kind?: "file"`, `filename?: string` (a file value, only to a bridge that says `files: true`; [above](#secrets)), `seal?: "grove-input-v2"` (the ciphertext is the hybrid box, only for a request that offered `pubkey2`), `signature: string` (base64 Ed25519 over the lines above, with `file` and the name added for a file). For a request of `kind` `input`. Answered by `ok` once the ciphertext was handed to the asker, or `error` (`That request isn't waiting...`, `That request has lapsed.`, `The signature doesn't match this request.`, `The ciphertext isn't a sealed value...`).


### `secrets.passkeys` (to the bridge)

`id`. Asks for the passkeys registered from a desktop browser. Answered by `secrets.passkeys`. A paired phone isn't in this list.

### `secrets.passkeys` (from the bridge)

`id`, `passkeys: { id: string, name: string, created: number, vault?: true, origin?: string }[]` (`created` in ms; `vault: true` for a passkey a phone enabled to use [the vault from its browser](#the-vault-from-a-desktop-browser); `origin` for a passkey of a [linked bridge](#secrets) this bridge's phone approved, only with `GM_SECRETS_TRUST`). No key material.

### `secrets.passkey.remove` (to the bridge)

`id`, `device: string` (a passkey's `id`). Answered by `ok`, or `error` `No passkey has that id.` (a phone's id is refused too). Removing it stops it approving at once.

### `secrets.link.watch` (to the bridge)

*Only with `GM_SECRETS_TRUST`; otherwise `unknown message`.* `id`, `origin: string` (the linked bridge's own origin). Sends this connection `secrets.link.pending` now and whenever the waiting requests change or a passkey is trusted, until it closes. Answered by `ok`, or `error` `This bridge doesn't trust that link.` when `origin` isn't listed. A linked bridge sends this as a client (`GM_SECRETS_LINKS`); [one passkey for linked machines](#secrets).

### `secrets.link.pending` (from the bridge)

`requests: { id, name, label, reason, worktree, agent, machine, pubkey, fingerprint, nonce, expires }[]` (the waiting typed-input requests, as a phone sees them: no value exists yet), `credentials: string[]` (the credential ids this bridge's phone approved for the watching origin).

### `secrets.link.trust` (to the bridge)

*Only with `GM_SECRETS_TRUST`.* `id`, `origin: string`, `credentialId: string` (base64url), `publicKey: string` (SPKI DER, base64), `alg: -7 | -8` (ES256 or Ed25519), `name?: string`. Asks this bridge's paired phone to trust a passkey registered at the linked bridge ([above](#secrets)). Answered by `secrets.link.trust`, or `error` (`This bridge doesn't trust that link.`, `That isn't a passkey this bridge can use (ES256 or Ed25519).`, `Too many asks. Wait a few minutes.`: five in five minutes). Asking again for the same passkey polls.

### `secrets.link.trust` (from the bridge)

`id`, `state: "waiting" | "trusted" | "denied" | "expired"`, `match: string` (`XXXX-XXXX`, derived from the key it was sent), `expires?: number`, `error?: string` (why a `denied` or `expired`, once).

### `secrets.link.untrust` (to the bridge)

*Only with `GM_SECRETS_TRUST`.* `id`, `origin: string`, `credentialId: string`. The linked bridge dropped a passkey: stop trusting it. Answered by `ok`.

### `secrets.link.provide` (to the bridge)

*Only with `GM_SECRETS_TRUST`.* `id`, `origin: string`, `request: string`, `credentialId`, `ciphertext`, `authenticatorData`, `clientDataJSON`, `signature` (as `POST /secret/<id>/provide` takes them). Checked against the passkey this bridge's phone approved for that origin, as [above](#secrets). Answered by `ok` once the ciphertext was handed to the asker, or `error` `The passkey wasn't accepted.`, the same for every failure.

## The vault

*Part of the `secrets` extension, and only when the machine turns it on (`GM_VAULT=on`): without it none of this is loaded, the messages below are answered `error` `unknown message ...`, and the socket knows no `vault-*` op.* A secret a phone typed can be **remembered** in a sealed [OpenBao](https://openbao.org) vault on the bridge's machine, and read back for an agent later, each time only by a phone's approval. [docs/vault.md](vault.md) says why OpenBao and how the bridge runs it; this section is the messages.

**It is sealed, and stays sealed.** The vault does not run between requests. For each approved operation the bridge starts `bao`, which comes up sealed, unseals it with the key the phone sent for this request, does the one thing under `grove/`, seals it and stops it. The unseal key lives on the phone (and in the user's 1Password, as a backup the phone makes): the bridge never keeps it, on disk or anywhere, and a stopped vault is a sealed one.

**One request, one key.** A request is opened by a phone (`vault.request`: `setup`, `store`, `reveal`, `list`, `forget`) or by an agent's process on the [request socket](#secrets) (`vault-read`). The bridge makes a fresh **X25519** key pair for it and tells every watching phone, in the request (`PendingRequest`, `kind` `vault`), the public half as `vaultKey` and its `fingerprint`. The private half stays in the bridge's memory until the request ends. A request lapses after 5 minutes. The `op`s:

| `op` | Asked by | What it takes | What it does |
| --- | --- | --- | --- |
| `setup` | a phone | `recipient` | initialises the vault (one key, threshold one), mounts `grove/`, makes the bridge's AppRole and policy, revokes the root token, seals. The new unseal key comes back sealed to `recipient` |
| `store` | a phone | `key`, `value` | writes `grove/<name>` |
| `reveal` | a phone | `key`, `recipient` | reads `grove/<name>`; the value comes back in `vault.result`, sealed to `recipient` (a one-time raw X25519 public key the phone makes), so a phone can show it to its own user |
| `read` | an agent | `key` | reads `grove/<name>`; the value goes to the asking process |
| `list` | a phone | `key` | the names under `grove/`, never a value |
| `forget` | a phone | `key` | deletes `grove/<name>`, every version |

`name` is an environment variable's name (letters, digits, `_`; at most 64), as for typed input. `setup` needs the vault installed and not yet set up; the rest need it set up.

**The seal** (`grove-vault-v1`) is the typed-input seal with its own label. The phone makes an ephemeral X25519 key pair (`epk`), computes the shared secret with the request's `vaultKey`, and derives a 32-byte key with HKDF-SHA256: salt `epk || vaultKey` (64 bytes), info `grove-vault-v1\n<request id>`. It seals the UTF-8 unseal key (the 44-character base64 string OpenBao printed) or value (at most 4096 bytes) with AES-256-GCM under a random 12-byte `iv`, with `<request id>\n<nonce>` as the additional data. The ciphertext is base64 of `epk (32) || iv (12) || encrypted || tag (16)`. For a `setup` or a `reveal` the bridge seals the other way: to the `recipient` the phone gave (a one-time raw X25519 public key, base64), with the same derivation (`epk || recipient`) and the same additional data, and the phone opens it with its private half.

**Post-quantum seal** (`grove-vault-v2`), additive and opt-in like the input's. Where the bridge's runtime has ML-KEM-768 it adds the request's one-time encapsulation key as `vaultKey2` (base64, 1184 bytes) next to `vaultKey` (and, for an `enroll`, the browser's as `recipient2` next to `recipient`). A phone or browser that knows v2 seals `key` and `value` to both exactly as for typed input (HKDF input `ss1 || ss2`, salt `epk || vaultKey || vaultKey2 || ct`, info `grove-vault-v2\n<request id>`; box `epk (32) || ct (1088) || iv (12) || encrypted || tag (16)`) and sends `seal: "grove-vault-v2"` in `vault.unseal`; the signed text then begins `grove-vault-v2`. Going the other way, a phone or browser that gives `recipient` may also give `recipient2` (its ML-KEM-768 encapsulation key, signed as an extra pair of lines `recipient2`, `<recipient2>` at the end of the text, and for a passkey in its challenge text the same way): the bridge then seals the setup's `key` or the reveal's `value` to both and says `seal: "grove-vault-v2"` in the answer (and, for an `enroll`, the box the phone made, in the poll). A side that sends neither is answered exactly as before. Test vectors: [`protocol/v1/vectors/vault-v2.json`](../protocol/v1/vectors/vault-v2.json).

**Unseals are signed.** `vault.unseal` counts only with the signature of a registered device over these lines, joined by `\n`: `grove-vault-v1`, the request `id`, its `op`, its `name` (`""` for none), its `nonce`, its `expires` (ms, decimal), its `fingerprint`, the lowercase hex SHA-256 of the `key`'s decoded bytes (`""` when it carries none), the same for the `value`, and the `recipient` as sent (`""` when none). The bridge checks the signature, that the request is still waiting and hasn't lapsed, and that the request carries what its `op` takes and nothing else, opens what was sealed (a key sealed to another request's key, or altered, is refused), and only then takes the request: a replay, a late or forged answer, or another request's answer releases nothing. A denial is a `secrets.decide` with `deny` (its `ref` is `""`); an `approve` of a vault request is refused.

**The socket.** Beside `read`, `ask` and `pair`, with the vault on:

```text
-> {"op":"vault-read","name":"API_TOKEN","reason":"why","pid":1234,"cwd":"/path"}
<- {"ok":true,"value":"..."}   or   {"ok":false,"error":"..."}     (held until the phone has answered)
-> {"op":"vault-has","name":"API_TOKEN"}
<- {"ok":true,"setup":true,"remembered":true}                       (no approval, nothing unsealed)
```

A remembered **file** comes back as `{"ok":true,"value":"<base64 of the file's bytes>","kind":"file","filename":"..."}` (to the asking process only); a text value is as before. `vault-read` has the same peer checks as `read`. `vault-has` answers from an index of names the bridge keeps (`names.json` in the vault folder, mode `0600`, names only) that `store`, `forget` and `list` update, so a process can tell whether to ask the phone at all.

**What is and isn't sent.** A vault request is told to phones like any other (the `secrets.pending` list; a push for an agent's request, `an agent wants to unseal the vault to read API_TOKEN`, and none for one the phone itself opened). The value goes to the asking process only (a `read`), or to the vault (a `store`). The unseal key reaches the bridge sealed and goes to `bao` over its Unix socket in a request body: never argv, the environment, a file, a log or the audit trail. The audit trail (`audit.log`) records `unsealed` with the op, the name and the device (and `revealed`, naming the device, once a reveal's value has been sealed to the phone), and `vault-failed` with a fixed message, never a value or a key; the vault keeps its own audit log, which hashes values (HMAC).

**It is contained.** Whatever the vault does (missing, swapped for another binary, sealed for good, corrupt, crashed, hung), the request that wanted it gets an error with a fixed message and every other part of the bridge goes on: the board, agents, notifications and typed secret input without storage. A binary whose SHA-256 isn't the one recorded when it was installed is not started. One operation runs at a time, and a watchdog (30 seconds, `GM_VAULT_TIMEOUT_SECONDS`) stops `bao` whatever state it is in. On Windows the same messages and the same sealed, stop-after-each-request behaviour apply: `bao` listens on the same kind of Unix socket (AF_UNIX), the folder is owner-only by NTFS ACL, and a Job Object stops it with the bridge.

### The vault from a desktop browser

*Also only with `GM_VAULT=on`: without it none of the routes below exist (`404`) and nothing here is loaded. Opt-in per passkey, and only for a browser and authenticator that support the WebAuthn **PRF** extension; every other browser, and every passkey not enabled, behaves exactly as above (the vault stays on the phone). The one thing that changes for registration is, precisely: with `GM_VAULT=on`, the answers of `POST /secret/pair/begin` and `POST /secret/pair/phone` carry `prf: true` and the registration page then asks the authenticator for the PRF extension when it creates the passkey (a security key offers PRF only for a credential made with it; an authenticator without PRF registers as before, and a passkey registered earlier must be registered again to use the vault from a browser). With the vault off those answers have no `prf` and the page sends no extension.*

A passkey registered with the bridge can be enabled, once, by a paired phone, to use the vault from the browser it lives in. **Where each copy lives:** the unseal key `K` stays on the phone (and the user's 1Password backup). The browser keeps one more copy, `W = AES-256-GCM(HKDF-SHA256(P, salt = credential id, info = "grove-vault-wrap-v1"), K)` with `grove-vault-wrap-v1`, the origin and the credential id as additional data, in its IndexedDB, where `P` is the 32-byte output of the passkey's PRF (`prf.eval.first` = the fixed salt `grove-vault-prf-v1`). `P` never leaves the authenticator and the page's memory. The bridge never holds `K` at rest: at enabling it only relays a box it can't open, and for one operation it sees `K` in memory exactly as it does for a phone's `vault.unseal`.

**Enabling.** The page makes a one-time X25519 key `R`, asks `POST /secret/vault/enroll/begin` for a challenge and does one passkey assertion with PRF; no PRF result stops there, with nothing sent. `POST /secret/vault/enroll` takes `{credentialId, recipient: R, authenticatorData, clientDataJSON, signature}`, the assertion's challenge being the SHA-256 of `grove-vault-enroll-v1`, the credential id, the bridge's challenge and `R`, joined by `\n`. Once the assertion checks (registered passkey, origin, RP ID, user presence and verification, a counter that moved on, one use of the challenge), the bridge opens a request of `kind` `vault`, `op` `enroll` (the usual push, titled `Vault in a browser: approve on this phone`), carrying `recipient` `R` and a `detail` of two lines, `Browser: ...` and `Passkey name: ...`, and answers `{id, expires, nonce, claim}` (`claim` is a secret only the asking page has). One enroll waits at a time (`409`), and more than five asks in five minutes get `429`.

**The match code (what a phone must do).** The browser and passkey names are the page's own claims, and a compromised bridge could put its own key in `recipient`, so **the phone derives the match code itself from the request's `recipient` and shows only that**, never a code, or any text claiming to be one, that arrives in `detail` or anywhere else from the bridge. The derivation: decode `recipient` from base64 to its 32 raw bytes (refuse anything else); compute SHA-256 over the UTF-8 bytes of `grove-vault-match-v1`, a line feed (`0x0A`), then the 32 raw bytes; take the first 12 hex digits (48 bits) of the digest in uppercase and write them as `XXXX-XXXX-XXXX`. The page shows the same code, computed from the key it made, never one the bridge sent. A person approves only a card whose code matches their own page's; a bridge that substitutes its own key can't make the two agree (it would need a second key with the same 48-bit code). The phone refuses an `enroll` card it can't derive a code for.

**Approving and confirming.** A phone answers with `vault.unseal`: `key` is `K` sealed **to `R`** (the `grove-vault-v1` box, as for a `reveal`, with `R` in place of the phone's one-time key), `recipient` is `R`, and the signature is over the usual vault text (it holds the hash of the box and `R`). The bridge checks the shape, that `recipient` is the request's, and the signature; it can't open the box and holds it in memory. `GET /secret/vault/enroll/<id>` answers `{state: "waiting" | "ready" | "denied" | "expired" | "done", key?}`, and **while `ready` it gives the same `key` on every poll** (a lost response, a reload or a second tab costs nothing) until the page confirms or five minutes after the approval. The page opens the box, wraps `K`, stores `W`, and only then calls `POST /secret/vault/enroll/<id>/confirm` with `{claim}`: **the passkey is enabled (`vault: true`) and the box dropped only by that**, and only with the claim the enrolling page was given (`400` `{"error":"That didn't go through. Nothing was enabled."}` for a wrong claim, an unknown or lapsed ask, or a passkey that has since been removed). A page that can't confirm deletes the copy it just stored. An approval nobody confirms enables nothing.

**Answering.** For a waiting vault request of `op` `store`, `read`, `reveal`, `list` or `forget` (never `setup`, never `enroll`): `GET /secret/<id>/info` gives `{kind: "vault", id, op, name, vaultKey, fingerprint, nonce, expires, reason, worktree, agent, machine, credentials}` (`credentials`: the enabled passkeys). The page makes an ephemeral Ed25519 key `e` and one passkey assertion whose challenge is the SHA-256 of `grove-vault-passkey-v1`, the request id, `op`, `name`, nonce, expiry, fingerprint, the `recipient` (`""` unless `op` is `reveal`) and `e`'s raw public key (base64), joined by `\n`. The same assertion's PRF output opens `W`. `K` (and a `store`'s value) is sealed to the request's `vaultKey` as a phone does, and `e` signs the same `vaultText` a phone signs, so the passkey vouches for `e` and `e` for the ciphertexts. `POST /secret/<id>/unseal` takes `{credentialId, key, value?, recipient?, ephemeral, ephemeralSignature, authenticatorData, clientDataJSON, signature}` (base64 for the boxes and the ephemeral key and signature, base64url for the assertion). The bridge answers only if the passkey is registered **and enabled**, the assertion checks as above, the request carries what its `op` takes and nothing else, and `e`'s signature is over the ciphertexts; any failure is `400` `{"error":"The passkey wasn't accepted."}` (the audit trail says which check) and nothing runs. Then it runs the one operation as for a phone: `{"ok":true, name?, names?, value?}` (a `reveal`'s value sealed to its `recipient`), or `{"ok":false,"error"}` with the vault's fixed message. The audit trail records `unsealed` with `note: "passkey"` and the passkey's device id.

**The page's own requests.** `GET /secret/vault` is the page; `GET /secret/vault/state` gives `{installed, setup, passkeys: [{credentialId, name, vault}], pending: [{id, op, name, worktree, agent, expires}]}` (the waiting requests a click on the page can finish: not a `setup`, `enroll` or `store`; no key or value); `POST /secret/vault/request` takes `{op, name?}` for a `store`, `reveal`, `list` or `forget` of the page's own (no push to the phones; `409` when no passkey is enabled, `429` after ten in five minutes) and gives `{id, expires}`.

**Removing it.** Removing the passkey (`secrets.passkey.remove`, `grove secret unpair-browser`, or a phone) deletes the device, so the bridge refuses it at once, and a page deletes its copy of `W` the next time it loads and sees the passkey isn't listed with `vault: true`. "Forget the copy in this browser" on the page deletes only that browser's copy: the passkey stays enabled, so another browser holding its own copy keeps working, and this one must be enabled again by a phone to use the vault. `POST /secret/vault/off` with `{credentialId}` clears the passkey's `vault` flag for **every** browser (the page offers it as "Switch the vault off for this passkey everywhere"); each browser's copy is then deleted when its page next loads.

### `vault.status` (to the bridge)

`id`. Answered by `vault.status`.

### `vault.status` (from the bridge)

`id`, `installed: boolean` (the `bao` binary is there and is the one that was installed), `setup: boolean` (the vault has been set up here), `together?: true` (the bridge takes a `store` with an `input`, below; a phone sends that form only to a bridge that says so), `reveal?: true` (the bridge takes the `reveal` op; a phone offers it only to a bridge that says so), `files?: true` (the bridge takes a `store` of a file, and `reveal` gives one back; [files as secrets](#secrets)), `vaultFileMax?: number` (with `files`: the most bytes a file may be to be remembered, 5242880; absent, 65536).

### `vault.request` (to the bridge)

`id`, `op: "setup" | "store" | "reveal" | "list" | "forget"`, `name?: string` (for `store`, `reveal` and `forget`). Answered by `vault.requested`, or `error` (`The vault isn't installed on this machine...`, `The vault isn't set up yet...`, `The vault is already set up.`, a bad name, `No phone is paired to approve secrets on this bridge.`). A `read` is an agent's, on the socket.

### `vault.requested` (from the bridge)

`id`, `request: PendingRequest` (`kind` `vault`, with `op`, `name` and `vaultKey` as above). Watching phones get the same request in `secrets.pending`.

### `vault.unseal` (to the bridge)

`id`, `request: string`, `device: string`, `key?: string` (the unseal key, sealed), `value?: string` (a `store`'s value, sealed), `kind?: "file"`, `filename?: string` (the `store`'s value is a file of at most `vaultFileMax` bytes, 5 MiB; the vault text gains the lines `file` and the name, as for `secrets.provide`), `recipient?: string` (a `setup`'s or `reveal`'s one-time X25519 public key, base64), `recipient2?: string` (with `recipient`: its ML-KEM-768 encapsulation key, base64) and `seal?: "grove-vault-v2"` (`key` and `value` are the hybrid boxes, only for a request that offered `vaultKey2`; [above](#secrets)), `input?: { request: string, ciphertext: string, kind?: "file", filename?: string }` (a `store` only: the waiting typed-input request, `kind` `input`, and its sealed value, as `secrets.provide` carries them, a file's `kind` and `filename` too), `signature: string` (base64 Ed25519 over the lines above). Runs the operation (start, unseal, do it, seal, stop: a second or two on a Pi) and is answered by `vault.result`, or `error` when it is refused before anything starts (`That request isn't waiting...`, `That device isn't registered.`, `The signature doesn't match this request.`, `The key couldn't be opened...`).

With `input`, the one `signature` covers both: it is over `grove-together-v1`, the vault text above and the input text of `secrets.provide`, joined by `\n`, each built exactly as it is alone from its own request. Everything is checked before anything runs: both requests waiting and not lapsed, the input ciphertext well formed, the signature. Any failure is an `error` and nothing is stored or handed over. Then the `store` runs, and only if it succeeded the ciphertext goes to the input's asker, as `secrets.provide` does (the audit trail has `unsealed`, then `provided`). If the store fails nothing is handed over and the input request stays waiting, so the phone can still send it with `secrets.provide`. Without `input`, nothing changes.

### `vault.result` (from the bridge)

`id`, `request: string`, `op`, `ok: boolean`, `seal?: "grove-vault-v2"` (the `key` or `value` below is the hybrid box, because the answer gave `recipient2`), and: for `store`, `read`, `reveal` and `forget` the `name` (a `read`'s value goes to the asking process, never here); for `list` the `names`; for `setup` the new unseal `key`, and for `reveal` the `value` (a stored file also has `kind: "file"` and its `filename`, and the sealed bytes are the file's), each sealed to the `recipient` (a name the vault doesn't have is the fixed error below, with no `value`); `provided: true` for a `store` that carried an `input` once the ciphertext was handed to the asker; when `ok` is false, a fixed `error` (`The vault wouldn't unseal with that key.`, `The vault took too long and was stopped.`, `The vault didn't start...`, `The vault has no secret called ...`). A failed operation has already ended the request: the asker is told too.

## Schedules

*The `schedules` extension.* grove's schedules (`grove schedule`: a nightly prompt, a review started when one is requested of the user, a recipe whose step asks the user) need something that runs all the time. The bridge is that on an always-on machine: every `GM_SCHEDULES_SECONDS` (default 120, at least 15) it runs `grove schedule tick` in each grove, which fires what is due, asks GitHub about the triggers (issues, PRs, checks) and advances the runs, with no terminal open. grove decides all of it; the bridge re-derives nothing and passes grove's JSON on as it is (`schedule list --json`, `schedule runs --json`), so a field grove adds reaches clients, and a client reads the fields it knows.

It fails safe. A grove without `grove schedule` is asked again only every 30 minutes, and `schedules` says `supported: false` with the reason. A grove that answers an error says it in `error`, and its schedules aren't ticked. A grove with no schedules is only listed. A grove that already runs its own `grove schedule tick --watch` (`runner: true`) is left to it, so nothing fires twice. The bridge runs one grove command of its own at a time. `GM_SCHEDULES=off` is the kill switch: the extension isn't loaded, nothing ticks, and the messages below are unknown.

**Approvals.** A step that asks the user (`ask=...`) leaves its run waiting. Phones are told once with a push notice, a `waiting` notice (`what: "approval requested"`, `tag` `schedule:<grove>:<run>`) holding the schedule's name and the question, and read the waiting runs in `approvals`. An answer is `schedules.approve`: grove checks that the run is waiting and refuses otherwise, and its refusal is the `error`. Unlike a [secret](#secrets), an approval releases nothing but a step grove would take anyway, so it is not signed: the connection's login (Tailscale) is the guard, as for `grove.do`.

`ScheduleApproval`: `run: number`, `schedule?: string`, `question?: string`, `repo?: string`, `url?: string`, `since?: number` (seconds, as grove records it).

### `schedules.list` (to the bridge)

`id?`, `grove?: string` (omit it to read every grove). Reads each grove now. Answered by `schedules`, or `error` for an unknown grove.

```json
{"t":"schedules.list","id":20}
```

### `schedules` (from the bridge)

`id?`, `groves: {grove, name?, supported, error, runner, schedules, approvals}[]`: `schedules` are the rows of `grove schedule list --json` as they are (`name`, `repo`, `trigger`, `steps`, `defined`, `paused`, `lastRun`, `error`, `running`); `approvals` are `ScheduleApproval`s; `error` is `""` when the last read was fine.

```json
{"t":"schedules","id":20,"groves":[{"grove":"local","name":"Build Box","supported":true,"error":"","runner":false,"schedules":[{"name":"nightly","trigger":"cron 0 2 * * *","paused":false,"running":1}],"approvals":[{"run":7,"schedule":"nightly","question":"Open a PR?","since":1790000000}]}]}
```

### `schedules.runs` (to the bridge)

`id?`, `grove?: string` (required when the bridge serves more than one grove), `name?: string` (only that schedule's runs). Answered by `schedules.runs`, or `error` (grove's reason).

### `schedules.runs` (from the bridge)

`id?`, `grove: string`, `runs: object[]` (grove's recorded runs: `id`, `schedule`, `at`, `trigger`, `status`, `steps`, `result`, as it says them), `approvals: ScheduleApproval[]`.

### `schedules.approve` (to the bridge)

`id?`, `grove?: string` (required when the bridge serves more than one grove), `run: number`, `decision?: "approve" | "deny"` (default `approve`). Runs `grove schedule approve|deny <run>`; an approval carries on with the run's next steps (which may start an agent, so it can take a while). Answered by `ok`, or `error` with grove's reason (`Run #7 is not waiting for an answer.`).

## Inbox

*The `inbox` extension.* Files shared from the phone to this machine through Tailscale's own file sending (Taildrop: the Android share sheet's Tailscale target, or `tailscale file cp` from another device). The bridge receives them into one folder, tells the phones what arrived, and the user, in a client, picks the agent a file is for: only then is it copied into that worktree as an [attachment](#attachments). Sending the other way is `grove send` (a command of grove's, not a message here).

**Off unless the machine turns it on.** Without `GM_INBOX=1` (grove's `config.json`: `"bridge": {"inbox": true}`) the extension isn't loaded, `bridge.extensions` doesn't list `inbox`, the messages below are `unknown message`, and Taildrop is left entirely to whoever uses it. Taildrop has one inbox per machine, so turning this on takes it over: the bridge runs `tailscale file get --wait` into a folder of its own, and what that command takes out of Tailscale's inbox is the bridge's from then on. Turning it off (and restarting the bridge) gives the inbox back; what is not yet fetched stays in Tailscale's inbox for whatever uses it next. Needs Tailscale's command line, and the user to be the Tailscale operator (`sudo tailscale set --operator=$USER`, once).

**Where, and what a file becomes.** `GM_INBOX_DIR` (default `~/.grove/inbox`, mode `0700`). Tailscale writes into `.incoming/` there; the bridge runs it in *rounds*, never with `--loop` (which never exits, and prints its errors to standard output for ever): a round waits for files, copies them and exits `0` once every one is whole, and then the next starts. Only after that clean exit are the files taken out of `.incoming/`, never while a round runs, and moved into the folder under a name of its own making: `<yyyymmddHHMMSS>-<4 random characters>-<name>`, where `<name>` is the sent name made safe (only letters, digits, `.`, `_` and `-` are kept; never a leading dot; at most 100 characters; a name that is nothing but that becomes `file`). Nothing is ever overwritten and a name never reaches outside the folder. The file is mode `0600` (never executable), and only a regular file is taken: a link, a folder or a device is deleted from `.incoming/`.

**Data from outside.** A file that arrives is never opened, run, rendered or given to an agent by the bridge. Not by MCP, not by a notification, not because of its name or type. The only way it reaches an agent is `inbox.assign`, which a client sends when the user picks a worktree for it, and which copies it as an attachment (so an attachment's rules apply: images, PDFs and text, up to 10 MB; anything else is refused and stays here).

**Limits.** `GM_INBOX_MAX_FILE_MB` (default 100) for one file and `GM_INBOX_MAX_MB` (default 1000) for the folder. A file over either is deleted at once instead of kept (the sender still has it), and the phone is told so. Files older than `GM_INBOX_DAYS` (default 14) are deleted while the inbox is on; turning it off deletes nothing. When the disk's free space is under `GM_INBOX_MIN_FREE_MB` (default 500), or Tailscale fails writing (a full disk), the bridge stops receiving and says so in `state` (`low-disk`): files then wait in Tailscale's own inbox, not lost, and it tries again every minute.

**Several bridges on one machine.** Only one receives: `.lock` in the inbox folder names the bridge process that does, and when it started (so a process id reused after a reboot is not taken for it). Another bridge reports `state: "other-bridge"` and looks again every minute. A lock whose process is gone, or that is empty or cut short, is taken over. **Grove or the bridge not running:** files wait in Tailscale's inbox and are fetched when the bridge starts. **A round that doesn't finish** (Tailscale exits with an error, the bridge is stopped or the disk runs low while a file is arriving): what is left in `.incoming/` may be cut short. The rule is one: everything in `.incoming/` is incomplete unless the round started with that folder empty and Tailscale exited `0`, so a leftover that could not be kept is never taken as whole later. It is never listed as whole and never silently deleted: it is kept, listed with `incomplete: true`, and the phone is told (`File may be incomplete: <name>`). The mark is saved before the file is listed; if it can't be saved (a full disk or quota: `state: "low-disk"`), the file stays in `.incoming/`, unlisted, and is tried again. The user decides: check it, assign it or remove it. Like any file it is deleted after `GM_INBOX_DAYS`. What an earlier run left in `.incoming/` is treated the same way at the next start.

**Nothing here keeps the bridge from starting.** A folder that can't be made, an unreadable lock or no `tailscale` command is `state: "error"` with a `reason`, and the bridge tries again (every minute; after a failed round, 5 seconds doubling to a minute, and the wait starts again at 5 seconds after a healthy round). An `error` or `low-disk` state stays until a round has run for a couple of seconds, so it doesn't flip back and forth at every retry. Tailscale's own message is mapped to the `reason` (not running or logged out, not the operator, no space); the disk running low while a round runs stops it (`low-disk`) and receiving resumes by itself when there is room.

**Told to phones.** Each file that is taken is an agent message to the paired phones (the [mobile extension's](#agent-messages), `kind: "agent"`): title `File received: <name>`, body its size, tag `inbox:<file>`. No contents ever.

`InboxFile`: `file: string` (its name in the folder, and its id in every message below), `name: string` (the name as sent, made safe), `bytes: number`, `type: string` (what the bytes are by sniffing, never by name: `image/png`, `image/jpeg`, `image/gif`, `image/webp`, `application/pdf`, `text/plain`, else `application/octet-stream`), `image: boolean`, `at: number` (ms since the epoch, when it was taken), `incomplete?: true` (only when set: receiving stopped before it was known to be whole, so it may be cut short).

### `inbox.watch` (to the bridge)

`id?`. Answered by `inbox`, and the connection gets a new `inbox` whenever the folder or `state` changes, until `inbox.unwatch` or it closes.

```json
{"t":"inbox.watch","id":40}
```

### `inbox.unwatch` (to the bridge)

`id?`. Stops the updates. Answered by `ok`.

```json
{"t":"inbox.unwatch","id":41}
```

### `inbox` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any?` | The `inbox.watch`'s, on its answer only |
| `state` | `string` | `receiving`, `other-bridge` (another bridge on this machine has the inbox), `low-disk` (waiting for space), or `error` (`reason` says why: no Tailscale, not the operator) |
| `reason` | `string?` | Why, when `state` is not `receiving` |
| `files` | `InboxFile[]` | Newest first |
| `bytes` | `number` | Their total size |
| `limit` | `number` | The folder's limit in bytes (`GM_INBOX_MAX_MB`) |
| `maxFile` | `number` | The limit for one file, in bytes |

```json
{"t":"inbox","id":40,"state":"receiving","files":[{"file":"20261213093000-1a2b-report.pdf","name":"report.pdf","bytes":48211,"type":"application/pdf","image":false,"at":1797154200000}],"bytes":48211,"limit":1048576000,"maxFile":104857600}
```

### `inbox.assign` (to the bridge)

`id?`, `file: string` (an `InboxFile`'s `file`), `grove?: string` (required when the bridge serves more than one), `repo: string`, `folder: string` (the worktree, as [`files.upload`](#filesupload-to-the-bridge) names it). The user's choice, never the bridge's: copies the file as an attachment in that worktree (the inbox keeps its own copy until `inbox.remove`). Answered by `inbox.assigned`, or `error`: `No such file in the inbox.`, `That worktree isn't on the board.`, `Which grove? This bridge serves more than one.`, and `files.upload`'s refusals for the file's type, size and the worktree's folder.

```json
{"t":"inbox.assign","id":42,"file":"20261213093000-1a2b-report.pdf","grove":"local","repo":"demo","folder":"quick-Thing"}
```

### `inbox.assigned` (from the bridge)

`id?`, `file: string`, and [`files.uploaded`](#filesuploaded-from-the-bridge)'s fields (`grove`, `repo`, `folder`, `path`, `relative`, `name`, `bytes`, `type`, `image`).

```json
{"t":"inbox.assigned","id":42,"file":"20261213093000-1a2b-report.pdf","grove":"local","repo":"demo","folder":"quick-Thing","path":"/home/me/dev/demo/quick-Thing/.grove/attachments/20261213093001-9f3c-report.pdf","relative":".grove/attachments/20261213093001-9f3c-report.pdf","name":"20261213093001-9f3c-report.pdf","bytes":48211,"type":"application/pdf","image":false}
```

### `inbox.remove` (to the bridge)

`id?`, `file: string`. Deletes the file from the inbox. Answered by `ok` (also when it was already gone); `error` `No such file in the inbox.` only for a name that is not a file name.

```json
{"t":"inbox.remove","id":43,"file":"20261213093000-1a2b-report.pdf"}
```

## Previews

*The `preview` extension.* An agent that starts a dev server in its worktree (`npm run dev`, Vite, anything that listens on a TCP port) can have its page looked at from the phone: the bridge lists the ports the worktree's processes listen on, and proxies one of them, HTTP and websockets (so hot reload works), behind the same Tailscale login as everything else.

**Off unless the machine turns it on.** Without `GM_PREVIEW=1` the extension isn't loaded, `bridge.extensions` doesn't list `preview`, and the messages below are `unknown message`. It needs Linux's `/proc` (a bridge on Windows or macOS answers each message with an `error` saying so, and a WSL grove served from Windows has none).

**Which worktree, and which ports.** A worktree is named by `grove`, `repo` and `folder`, and must be on that grove's board right now (`That worktree isn't on the board.`): grove says which worktrees there are and where. The ports are a fact about the machine, read from `/proc` when asked: the listening TCP sockets held by processes whose working directory is the worktree's `path` or inside it, of this machine's user only. A process is described by its name and its script's file name (`node vite`), never its arguments.

**The preview listener.** The proxy is a second loopback port, `GM_PREVIEW_PORT` (default `7342`), put on the tailnet on an https port of its own: `tailscale serve --bg --https=8443 http://127.0.0.1:7342` (`GM_PREVIEW_HTTPS_PORT`, default `8443`, is the port clients are told). Never `tailscale funnel` it: nothing is meant to reach it from outside the tailnet. It is a separate origin from the bridge on purpose: the dev server's page is code the bridge didn't write, and on the bridge's origin it could open `/ws` as the user (so never list it in `GM_TRUSTED_ORIGINS` either). The page runs at the root of that origin, as a dev server expects, so absolute paths and Vite's `/@vite/client` and hot-reload socket work unchanged.

- `GET /__grove/preview/<token>[?to=<path>]` (the `path` of a `preview` answer) sets the cookie `grove_preview` (`HttpOnly`, `SameSite=Lax`, `Secure` unless the bridge runs with `GM_ALLOW_LOCAL=1`) and redirects to `to` (a path on that origin; default `/`).
- Every other request, websocket upgrades included, is proxied to the port the cookie names: hop-by-hop headers, the Tailscale headers and the `grove_preview` cookie are taken out; `Host`, `Origin` and `Referer` become the dev server's own (a dev server checks them); `X-Forwarded-Host` and `X-Forwarded-Proto` say what the browser sees. A redirect to the dev server's own address is rewritten to a path.
- Each request needs the Tailscale login ([Connecting](#connecting)), and it must be the login that opened the preview; otherwise `404`, as for no cookie or an unknown one. While a preview is browsed, its port is checked again at most every 10 seconds to still be the worktree's; if it isn't, `502` with a page saying so, as when the dev server doesn't answer.
- One preview per browser at a time: opening another moves the cookie. A link lasts 12 hours unused, and not past a restart of the bridge (ask again with `preview.open`).

`PreviewPort`: `port: number`, `address: string` (as the kernel says it: `127.0.0.1`, `0.0.0.0`, `::1`, `::`; a wildcard is reached on loopback), `pid: number` (the lowest, when several processes share the socket), `command: string`.

### `preview.list` (to the bridge)

`id?`, `grove?: string` (required when the bridge serves more than one grove), `repo: string`, `folder: string`. Answered by `preview.ports`, or `error` (`That worktree isn't on the board.`, why previews aren't available here).

```json
{"t":"preview.list","id":30,"grove":"local","repo":"demo","folder":"quick-Thing"}
```

### `preview.ports` (from the bridge)

`id?`, `grove: string`, `repo: string`, `folder: string`, `ports: PreviewPort[]` (empty when nothing in the worktree listens).

```json
{"t":"preview.ports","id":30,"grove":"local","repo":"demo","folder":"quick-Thing","ports":[{"port":5173,"address":"::1","pid":4242,"command":"node vite"}]}
```

### `preview.open` (to the bridge)

`id?`, `grove?: string`, `repo: string`, `folder: string`, `port: number` (one `preview.ports` listed). Checks the port is still the worktree's and answers `preview`; the same login, worktree and port again gets the same link. `error`: `Nothing in <folder> listens on port <port>.`, `The preview listener isn't running: <why>.`, and `preview.list`'s.

```json
{"t":"preview.open","id":31,"grove":"local","repo":"demo","folder":"quick-Thing","port":5173}
```

### `preview` (from the bridge)

`id?`, `grove`, `repo`, `folder`, `port: number`, `address: string` (the one proxied), `path: string` (`/__grove/preview/<token>`), `httpsPort: number`, `url?: string`. Open `url` when it comes (the bridge knows its address: `GM_PREVIEW_URL`, or `http://127.0.0.1:<port>` with `GM_ALLOW_LOCAL=1`); otherwise `https://<the bridge's host>:<httpsPort><path>`, the host being the one the client connects to.

```json
{"t":"preview","id":31,"grove":"local","repo":"demo","folder":"quick-Thing","port":5173,"address":"::1","path":"/__grove/preview/0123456789abcdef0123456789abcdef","httpsPort":8443}
```

### `preview.close` (to the bridge)

`id?`, `path: string` (a `preview`'s `path`). Forgets that link (only the login that opened it can); the page stops loading. Answered by `ok`, whether or not the link was still open.

## MCP

*The `mcp` extension.* The bridge is also a [Model Context Protocol](https://modelcontextprotocol.io) server, so an agent that isn't Grove's own (Claude Code, OpenCode, ChatGPT, any MCP client) can read and drive grove without a shell. It adds no WebSocket messages: it is the HTTP endpoint [`/mcp`](#post-mcp), behind the same [Tailscale login and Origin rules](#connecting) as everything else, and a stdio server, `bun bridge/mcp/stdio.ts`, for a local client that starts its server as a process (it reads this machine's groves and herdr itself, so it needs no running bridge and no Tailscale; `--act` or `GM_MCP_ACCESS=act` lets it act, else it reads only).

**grove decides, the bridge relays.** Every act tool runs the same checked grove action the phone's buttons run (`grove.do`), so grove's checks and refusals come back as the tool's error, in its own words. Nothing removes a worktree, publishes, or passes `--force`: those aren't tools.

**The permission level** is chosen when a client connects, on the URL it is given: `/mcp` is **read only**, `/mcp?access=act` may also **act**. It is fixed for the session. A read-only session isn't even listed the act tools, and calling one anyway is refused (`isError`, "this connection is read-only"). `GM_MCP_ACCESS=read` caps the whole bridge: an `access=act` initialize is then refused with `403`. `GM_MCP=off` is the kill switch: the extension isn't loaded and `/mcp` is a `404`.

**Tools.** Read: `grove_board` (every worktree with its agent's state, ticket and PR, review requests, my PRs; start here), `grove_worktree` (one in detail, with the question its agent is blocked on), `grove_transcript` (the tail of its agent's conversation), `grove_tickets`, `grove_epic`, `grove_usage` (plan limits, and a worktree's model, context, tokens and cache hits), `grove_events`. Act: `grove_start_quick`, `grove_start_ticket`, `grove_prompt` (refused while the agent waits on a question), `grove_answer` (choose one of that question's options; refused if the choices changed), `grove_finish` (tells an idle or done agent to run its `/finish-ticket` skill; the PR is grove's), `grove_nudge`. A worktree is named by `repo` and `folder` (and `grove` when the bridge serves more than one); a tool that is refused says why.

**Events.** What happened, three ways to see it: `grove_events` with `since` (the id of the last event you have) and `wait_seconds` (up to 55) returns the events after it, or waits for the next, for a client that ignores notifications; the same events go out as `notifications/message` (logger `grove`, `data` the event) on the session's `GET /mcp` stream. The last 200 are kept. Each is `{id, at, event, ...}`:

| `event` | When | Fields besides `id`, `at` |
| --- | --- | --- |
| `agent.waiting` | An agent went to blocked: it asks something | `pane`, `agent`, `status`, and `grove`, `repo`, `folder` (else `workspace`) |
| `agent.finished` | An agent went from working to done or idle | the same |
| `pr.changed` | A worktree's PR changed state, review decision or got failing checks | `grove`, `repo`, `folder`, `number`, `url`, `changed: {state?: [from, to], decision?: [from, to], checks?: "failing"}` |
| `secret.requested` | An agent asked for a [secret](#secrets) | `title`, `body`: where, who and which reference, never a value |

A first read of anything tells nothing, and the bridge reads grove's board for PRs only while a session listens or an agent has used a tool in the last minute.

## Share links

*The `share` extension.* Two kinds of link to hand out: a **prompt link**, a ready-made prompt (for yourself from a PR comment, or for someone else) that opens Grove Mobile with it as a draft; and a **watch link**, which lets someone on the tailnet watch one worktree's chat, read-only, for a while. `GM_SHARE=off` is the kill switch: the extension isn't loaded and every message below is unknown.

**Prompt links** are signed by the bridge (HMAC-SHA256, with a 32-byte key made the first time one is needed and kept in `GM_SHARE_DIR/prompt.key`, `0600`). A link comes in two forms with the same query, `v=1`, `grove`, `repo`, `folder?`, `exp?` (ms; absent: never), `text` and `sig`:

- `grove-mobile://prompt?bridge=<the bridge's https address>&...`, the app's own;
- `https://<bridge>/share/prompt?...`, a page the bridge serves to its allowed logins: the draft, checked, with a button that opens the app link. A browser opening it sends nothing.

The app reads either form by asking the bridge it names, `share.prompt.open`; the bridge answers the draft only when its own key signed exactly those fields and the link hasn't expired. **A prompt link never sends anything by itself**: the draft is shown, and the person sends it or not. `bun run share:prompt -- --repo <repo> [--folder <folder>] "<prompt>"` prints a link on the bridge's machine (for an agent writing a PR comment), signed with the same key.

**Watch links** are off unless the bridge runs with `GM_SHARE_WATCH=on`. The owner makes one for a worktree on grove's board (`share.link.create`), for 5 minutes to 24 hours (default 60), optionally for one Tailscale login only (`viewer`). Its URL is `https://<bridge>/share/watch#<token>`: the token (24 random bytes) is in the fragment, which a browser never sends, so it reaches no log or `Referer`; the bridge keeps only its SHA-256 (`GM_SHARE_DIR/watch-links.json`), and sends the token once, in `share.link`. Whoever opens it must be on the tailnet (a `Tailscale-User-Login`; [Connecting](#connecting)), but needn't be in `GM_ALLOW_USERS`: on the `/share/watch` paths only, and only while watch links are on, such a login is let through, and the token decides. Every other path stays `403` for them.

- **Read-only.** The viewer gets the chat of the agent running in that worktree (the same items as [`chat`](#chat-from-the-bridge), without prompt cards, the status line or the terminal), reopened when the agent's session changes, and the agent's status. Nothing a viewer does reaches a pane.
- **Messages wait for the owner.** A viewer may write (up to 2,000 characters, at most 3 waiting per viewer per link). The owner's clients see it in `share.links`; paired phones get a `waiting` notice (`what: "message to approve"`, saying who, not what). `share.decide` with `approve` types it into the agent's pane and presses Enter; `deny` drops it. Either way the viewer is told. Waiting messages aren't kept across a restart.
- **Revocable, and time-limited.** `share.link.revoke` ends every open viewer at once (they are told, and their stream closes), and the link opens nothing more; an expired link is the same, checked on every request and every 30 seconds.

`WatchLink`: `id: string`, `grove`, `repo`, `folder: string`, `by: string` (the login that made it), `viewer: string` (`""`: anyone on the tailnet with the link), `created`, `expires: number` (ms), `watching: number` (viewers now).

`SharedMessage`: `id: string`, `link: string` (the watch link's `id`), `grove`, `repo`, `folder: string`, `from: string` (the viewer's login), `text: string`, `at: number` (ms).

### `share.prompt.create` (to the bridge)

`id`, `grove?: string` (required when the bridge serves more than one grove), `repo: string`, `folder?: string` (a worktree; omit it for the repo), `text: string` (up to 4,000 characters), `days?: number` (0 to 365; default 0, never expires). Answered by `share.prompt`, or `error`. The https address in the links is `GM_PUBLIC_URL`, else the one the connection came in on.

```json
{"t":"share.prompt.create","id":30,"repo":"demo","folder":"quick-Thing","text":"Rebase on main and run the tests."}
```

### `share.prompt` (from the bridge)

`id?`, `link: string` (the `grove-mobile://` form), `url: string` (the https page; `""` when the bridge has no address for itself), `expires: number` (0: never).

### `share.prompt.open` (to the bridge)

`id`, `link: string` (either form, or its query). Answered by `share.draft`, or `error`: `This prompt link wasn't made by this bridge, or it was changed.`, `This prompt link has expired.`, `That isn't a prompt link.`

### `share.draft` (from the bridge)

`id?`, `grove`, `repo`, `folder: string` (`""` for a repo), `text: string`, `expires: number`. Show it as a draft; send nothing.

### `share.link.create` (to the bridge)

`id`, `grove?: string`, `repo: string`, `folder: string`, `minutes?: number` (5 to 1,440; default 60), `viewer?: string` (only this login may open it). The worktree must be on grove's board. Answered by `share.link`, or `error` (`Watch links are off on this bridge (GM_SHARE_WATCH=on turns them on).`, `That worktree isn't on grove's board.`).

### `share.link` (from the bridge)

`id?`, `link: WatchLink`, `url: string` (`https://<bridge>/share/watch#<token>`; the only time the token is sent).

### `share.link.revoke` (to the bridge)

`id`, `link: string` (a `WatchLink`'s `id`). Answered by `ok`, or `error` when there's no such link.

### `share.watch` (to the bridge)

`id`. Sends this connection `share.links` now and whenever a link, a viewer count or a waiting message changes, until `share.unwatch` or the connection closes. Answered by `ok`.

### `share.unwatch` (to the bridge)

`id`. Stops `share.links`. Answered by `ok`.

### `share.links` (from the bridge)

`watch: boolean` (whether watch links are on), `links: WatchLink[]`, `messages: SharedMessage[]` (waiting, oldest first).

```json
{"t":"share.links","watch":true,"links":[{"id":"a1b2c3d4e5f6","grove":"local","repo":"demo","folder":"quick-Thing","by":"owner@example.com","viewer":"","created":1790000000000,"expires":1790003600000,"watching":1}],"messages":[]}
```

### `share.decide` (to the bridge)

`id`, `message: string` (a `SharedMessage`'s `id`), `decision: "approve" | "deny"`. Answered by `ok` once it was typed (or dropped), or `error`: the message isn't waiting, or no agent runs in that worktree now (the message stays waiting).

## Turn diffs

*Provided by the `diff` extension (`bridge.extensions` lists `"diff"`).* What an agent's turn changed in its worktree, so a phone can show it for review before the user replies. Read-only, and only the worktree of the pane asked about: a client names a pane, never a path. A bridge without the extension answers `unknown message diff.get`; a client shows the view only when `bridge.extensions` lists `diff`.

The bridge notes a tree of the worktree (a throwaway git index: the repo's own index, refs and files are untouched; `.gitignore` is honored) when a pane's agent goes from not working to working. That is "the state before the turn". The notes are kept in memory, one per pane, so a bridge restart forgets them (and a pane that was already working then has none).

### `diff.get` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in the answer |
| `pane` | `string` | The pane id |
| `base` | `"turn" \| "branch"?` | `turn` (default): against the state when the pane's current turn began, or its last turn's when it is not working. `branch`: against the merge-base with the repo's default branch (`origin/HEAD`, else `main` or `master`), also what was committed before this turn |
| `maxFile` | `number?` | Bytes of diff per file, 1,000 to 100,000 (default 20,000) |
| `maxTotal` | `number?` | Bytes of diff per answer, 10,000 to 500,000 (default 200,000) |

```json
{"t":"diff.get","id":"d1","pane":"w1:p1","base":"turn"}
```

### `diff` (from the bridge)

`id` (the request's, when it had one), `pane: string`, `base: "turn" | "branch"` (what the answer is against: `branch` also when `turn` was asked and there was no turn start, see `note`), and either `error: string` or:

| Field | Type | Meaning |
| --- | --- | --- |
| `ref` | `string` | What it is against: `turn start`, `last turn`, or the branch's name (`origin/main`) |
| `files` | `DiffFile[]` | The changed files by path, at most 500 |
| `stats` | `{files, added, deleted}` | Totals over every changed file, also those cut or past the 500 |
| `truncated` | `boolean` | Anything was cut: a file's diff, a file's content (collapsed), files past the answer's size or the 500 |
| `note` | `string?` | Why the answer isn't what was asked, e.g. `No turn baseline yet: showing the branch diff.` |

`DiffFile`: `path: string`, `oldPath: string?` (a rename's old path), `status: "added" | "modified" | "deleted" | "renamed"`, `added`, `deleted: number | null` (`null` for a binary file), `binary: boolean` (listed with no content), `collapsed: boolean` (a lock or generated file, or a secrets file such as `.env`: its counts only), `cut: "file" | "total" | null` (its diff stopped at the per-file size, or the answer's size was used up), `diff: string` (the unified diff from its first `@@`; `""` for a binary or collapsed file or one dropped for `total`).

```json
{"t":"diff","id":"d1","pane":"w1:p1","base":"turn","ref":"turn start","files":[{"path":"src/a.ts","status":"modified","added":3,"deleted":1,"binary":false,"collapsed":false,"cut":null,"diff":"@@ -1,2 +1,4 @@\n a\n-b\n+c\n+d\n+e\n"},{"path":"logo.png","status":"added","added":null,"deleted":null,"binary":true,"collapsed":false,"cut":null,"diff":""},{"path":"bun.lock","status":"modified","added":120,"deleted":80,"binary":false,"collapsed":true,"cut":null,"diff":""}],"stats":{"files":3,"added":123,"deleted":81},"truncated":true}
```

`error`: `no such pane`, `That pane isn't in a worktree.`, `Not a git worktree.`, `No base branch to compare with.`, `Could not read the worktree.`, `Could not read the changes.`

## Feedback

*Part of the `feedback` extension: send these only when `bridge.extensions` lists `"feedback"`.* A report about grove or about the phone app, with screenshots, filed as a GitHub issue with the `gh` login of the person whose machine the bridge runs on. The repository is one of two the grove knows: `target` `"grove"` (`bareridge/grove`) or `"app"` (`bareridge/grove-mobile`). A client never names a repository. **Both are public.**

A client:

1. Sends `feedback.check` when the report screen opens. `ready: false` shows `message`; `attach: false` means only text can be sent.
2. Uploads each picture with [`POST /upload`](#post-upload) to the same bridge, and keeps the `path` it answers. PNG, JPEG or WebP, at most `limits.pictures` of them, each at most `limits.pictureBytes`.
3. **Shows the whole report and gets a yes**: the repository, that it is public, the title, the text, the `footer` the grove appends, and each picture, saying anything private in them must already be covered. The bridge files what it is sent without asking again.
4. Sends `feedback.send` with a `request` id of its own, made once per report. After a dropped connection or no answer, send the same message with the same `request` again: it is filed once.

The grove does the rest (`grove feedback`): it masks what looks like a secret in the title and text, appends the footer (grove's version and channel and the system; no machine, repo, branch, folder or account name), sends each picture as a copy without its metadata (location, camera, comments, appended data) under a neutral name, and runs `gh issue create`.

### `feedback.check` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in the answer |
| `grove` | `string?` | Which grove files it; unset, one on the bridge's own machine, else the first |

```json
{"t":"feedback.check","id":"f1"}
```

### `feedback.status` (from the bridge)

The answer to `feedback.check`. Nothing is created or uploaded by asking.

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | The request's |
| `grove` | `string?` | The grove asked |
| `ready` | `boolean` | A report can be sent |
| `attach` | `boolean` | Pictures can be sent with it (`gh` has `issue create --attach`) |
| `login` | `string?` | The GitHub account it would be filed as, when `ready` |
| `reason` | `string?` | Why not (or why no pictures): `no-gh`, `no-login`, `gh-too-old`, `old-grove` (the grove has no `feedback` command), `bad-input`, `failed`, `unknown` |
| `message` | `string?` | The same as a line to show |
| `repos` | `{target, repo}[]?` | The two targets and their repositories |
| `footer` | `string?` | What the grove appends to the text, after a `---` line (plus `- Kind: bug` or `- Kind: idea` when `kind` is sent) |
| `limits` | `object?` | `pictures` (count), `pictureBytes`, `title`, `text` (characters) |

The bridge gives grove 90 s to answer; after that it is `failed` (nothing is sent by asking).

`repos`, `footer` and `limits` come from grove: they are missing when it couldn't be asked (`old-grove`, `failed`, `unknown`, `bad-input`).

```json
{"t":"feedback.status","id":"f1","grove":"local","ready":true,"attach":true,"login":"octo-dev","repos":[{"target":"grove","repo":"bareridge/grove"},{"target":"app","repo":"bareridge/grove-mobile"}],"footer":"Sent with `grove feedback`.\n- grove: 1.2.5-edge.7 (edge)\n- System: Linux, kernel 6.12.0, x86_64","limits":{"pictures":6,"pictureBytes":10485760,"title":200,"text":16000}}
{"t":"feedback.status","id":"f1","grove":"local","ready":false,"attach":false,"reason":"no-login","message":"gh can't reach your GitHub account: log in with `gh auth login`."}
```

### `feedback.send` (to the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any` | Echoed in the answer |
| `request` | `string` | The report's own id, 8 to 64 letters, digits, `_` or `-` (a UUID does). The same id again is not filed twice |
| `target` | `"grove" \| "app"` | About grove, or the phone app |
| `text` | `string` | What is wrong or wanted, at most 16,000 characters |
| `title` | `string?` | At most 200 characters; unset, the text's first line |
| `kind` | `"bug" \| "idea"?` | |
| `pictures` | `string[]?` | The `path`s [`POST /upload`](#post-upload) answered on this bridge, at most 6. Any other path is refused |
| `textOnly` | `boolean?` | Leave `pictures` out (after `gh-too-old`) |
| `grove` | `string?` | As in `feedback.check` |

```json
{"t":"feedback.send","id":"f2","request":"3b1f6f2e-8d0a-4c57-9a57-2f1d9d3c4e10","target":"app","kind":"bug","title":"The board stays empty","text":"After reconnecting, the board stays empty until I restart the app.","pictures":["/home/me/.cache/grove-mobile/uploads/20261227101500-1a2b-screen.png"]}
```

### `feedback.sent` (from the bridge)

The answer to `feedback.send`. It can take minutes: pictures are uploaded. Keep the report until it says `ok`.

| Field | Type | Meaning |
| --- | --- | --- |
| `id`, `request` | `any`, `any` | The request's |
| `ok` | `boolean` | The issue exists |
| `url` | `string?` | The issue, when `ok` |
| `target`, `repo` | `string?` | Where it was filed |
| `pictures` | `number?` | How many pictures were given to it |
| `warning` | `string?` | Filed, but not every picture was uploaded: show it with the URL |
| `duplicate` | `boolean?` | This `request` had been filed already: `url` is that issue |
| `reason` | `string?` | When not `ok`: `bad-input`, `bad-picture`, `no-gh`, `no-login`, `gh-too-old`, `old-grove`, `failed` (nothing was filed: it can be sent again, with the same `request`), `in-progress` (ask again in a moment), `unknown` (it **may** have been filed: tell the user to look in the repository's issues; only a new `request` sends it again) |
| `message` | `string?` | The same as a line to show |

Once `gh issue create` has started, a failure is `failed` only when GitHub refused the report (a 4xx, not logged in). A connection error, a 5xx, a timeout, an interrupt or an error grove doesn't know is `unknown`, and the same `request` keeps answering `unknown`.

```json
{"t":"feedback.sent","id":"f2","request":"3b1f6f2e-8d0a-4c57-9a57-2f1d9d3c4e10","ok":true,"target":"app","repo":"bareridge/grove-mobile","url":"https://github.com/bareridge/grove-mobile/issues/1","pictures":1}
{"t":"feedback.sent","id":"f2","request":"3b1f6f2e-8d0a-4c57-9a57-2f1d9d3c4e10","ok":false,"reason":"gh-too-old","message":"This gh is too old to send pictures (no `gh issue create --attach`): update GitHub CLI, or send only the text (--text-only)."}
```

## Updates

The bridge can update itself from `origin/main`, or `origin/edge` on the edge channel ([README](../README.md#automatic-updates)). When it does, its version changes.

### `update.check` (to the bridge)

Settings → Check for updates. No fields. Answered with `update`.

### `update` (from the bridge)

Either `updated: false`, `reason: string` (`up to date`, `this bridge doesn't update itself`, why not), `version: string`; or `updated: true`, `from: string`, `to: string` (short commits), `restart: boolean` (bridge code changed: the bridge exits a moment later and the connection drops), `files: string[]`. Either way `channel: "stable" | "edge"`, the channel it followed (as `bridge.channel`; not sent by an older bridge).

### `version` (from the bridge)

`version: string`. The bridge moved to a new build (by `update.check` or its own timer); sent to every connection. A web client reloads its page when idle; a native one has nothing to reload, but knows the bridge may now speak more of this protocol.

## Replies and errors

### `ok` (from the bridge)

`id`: the request succeeded; for a `send` whose `once` key was already typed, also `duplicate: true`. For `send`, `keys`, `choose` and the `space.*` messages, and the `notify.*` messages, whose answers carry more fields (each says which).

### `error` (from the bridge)

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `any?` | The request's `id`, when it had one |
| `message` | `string` | What went wrong, to show as is |

Besides each message's own errors: `bad json` (the frame wasn't JSON; no `id`), `unknown message <t>` (this bridge doesn't know that type: it is older than the client), and herdr's own error when a call to it fails.

## HTTP endpoints

All of them go through the same [authentication](#connecting).

### `GET /ws`

The WebSocket. A failed upgrade: `400`, `WebSocket upgrade failed`; an `Origin` the bridge doesn't trust: `403` ([the Origin rule](#connecting)).

### `GET /secret/`

*Part of the `secrets` extension; every path that starts with `/secret/`.* The pages where a request for typed input is answered at a desktop, and where a passkey is registered ([Secrets](#secrets)). Every answer is `Cache-Control: no-store` with a CSP that allows the page's own script and style only, and every route is behind the bridge's login like the rest. A `POST` with an `Origin` header other than the bridge's own address, a body that isn't a JSON object, or one over 16 KB is refused with `400` before anything is looked at.

| Route | What |
| --- | --- |
| `GET /secret/<id>` | The page (HTML) for the request with that id |
| `GET /secret/<id>/info` | What the page shows, as JSON: `id`, `name`, `label`, `reason`, `worktree`, `agent`, `machine`, `fingerprint`, `pubkey`, `nonce`, `expires` (the request, as a phone sees it) and `credentials` (the registered passkeys' credential ids, base64url). `404` `{"error"}` when the request isn't waiting |
| `POST /secret/<id>/provide` | `{credentialId, ciphertext, authenticatorData, clientDataJSON, signature}` (base64url; the ciphertext is base64). `{"ok":true}` once the ciphertext was handed to the asker; otherwise `400` `{"error":"The passkey wasn't accepted."}`, the same for every failure |
| `GET /secret/pair` | The page that registers a passkey |
| `POST /secret/pair/phone` | `{name?}` gives `{id, expires, challenge, user, match}` and asks the paired phones to approve a registration; `409` when none is paired or another ask is waiting, `429` after too many |
| `GET /secret/pair/phone/<id>` | `{state}`: `waiting`, `approved`, `denied` or `expired` |
| `POST /secret/pair/begin` | `{code}` gives `{challenge, user}` (base64url) for a live code; `400` `{"error":"That code isn't valid."}` otherwise |
| `POST /secret/pair/finish` | `{code` (or `request`, the id of a phone-approved ask)`, name?, credentialId, publicKey, alg, authenticatorData, clientDataJSON}` (base64url; `publicKey` is the SPKI DER) gives `{"ok":true}`, or `400` `{"error":"That registration wasn't accepted."}` |
| `GET /secret/_/<file>` | The pages' own `page.js`, `seal.js`, `pair.js`, `vault.js`, `vaultseal.js` and `page.css`, and nothing else |
| `GET /secret/link/<peer>/<id>`, `GET /secret/link/<peer>/<id>/info`, `POST /secret/link/<peer>/<id>/provide`, `POST /secret/link/<peer>/trust` | With `GM_SECRETS_LINKS` only (`404` otherwise): a linked peer's request on this bridge's page, as in [one passkey for linked machines](#secrets). `info` is the peer's request as above plus `peer` (its host), `credentials` (this bridge's passkeys the peer's phone trusts) and `untrusted` (`{credentialId, name}` of those it doesn't yet). `provide` takes the same body as `POST /secret/<id>/provide` and forwards it untouched; the same fixed `400` for every failure. `trust` takes `{credentialId}` and answers `{state, match, expires?, error?}` (`state` as in `secrets.link.trust`; post again to poll; `match` is `""` if the peer derived another code than this bridge did). `409` when the link is down or the page isn't opened at the address this bridge told the peer |
| `GET /secret/vault`, `GET /secret/vault/state`, `POST /secret/vault/request`, `POST /secret/vault/off`, `POST /secret/vault/enroll/begin`, `POST /secret/vault/enroll`, `GET /secret/vault/enroll/<id>`, `POST /secret/vault/enroll/<id>/confirm`, `POST /secret/<id>/unseal` | With `GM_VAULT=on` only (`404` otherwise): the vault from a browser with a passkey, as in [The vault from a desktop browser](#the-vault-from-a-desktop-browser). `GET /secret/<id>/info` of a vault request answers `{kind: "vault", ...}` there |

### `POST /upload`

A file or photo from the phone, saved on the bridge's machine so the agent can read it.

- Body: the file's bytes, as is (not multipart). Up to 25 MB (26,214,400 bytes).
- Header `X-Filename`: its name, URI-encoded. The bridge keeps letters, digits, `.`, `_` and `-` of it.
- `200`: `{"path": string, "name": string, "bytes": number, "image": boolean}`. `path` is where it was saved, to put in a message as `@<path>`.
- `413`: `{"error": "That file is too large (25 MB max)."}` (by `Content-Length`); `400`: `{"error": string}` (empty, too large, couldn't be saved); `403`: an `Origin` the bridge doesn't trust.
- From a page on a trusted origin (`GM_TRUSTED_ORIGINS`), so a web app served by one bridge can upload for a pane on another: every answer carries `Access-Control-Allow-Origin: <that origin>`, and `OPTIONS /upload` answers the browser's preflight with `204` (`POST`, headers `content-type, x-filename`). A client with no `Origin` needs neither.

Uploads are kept for 7 days in `~/.cache/grove-mobile/uploads` (`GM_UPLOAD_DIR`; the folder keeps its name from before the bridge had its own repository).

### `POST /upload/big`

Starts a **big upload**: a file too large for `POST /upload` (25 MB) or `files.upload` (10 MB), sent in chunks that can stop and continue (a screen recording, a log bundle, a build). Additive: `POST /upload` and `files.upload` are unchanged. A bridge that takes big uploads says so in `bridge.bigUploads` (`{max, chunk}`, see [`bridge`](#bridge-from-the-bridge)); with no `bigUploads` the paths below answer `404`, and a client uses `POST /upload` for files up to 25 MB.

The steps: `POST /upload/big` (start) → `PUT /upload/big?id=` for each chunk, at its offset → `POST /upload/big/finish?id=`. After a dropped connection, a client asks [`GET /upload/big?id=`](#get-uploadbig) how far the bridge got and sends on from there; the same after the bridge restarted. Nothing is held in memory: chunks are written straight to disk in a staging folder (`.big/` inside the upload folder), and the file appears under its name only at `finish`, after its size (and its hash, when the client gave one) were checked.

Body: JSON (`content-type: application/json`), at most 4096 bytes.

| Field | Type | Meaning |
| --- | --- | --- |
| `name` | `string` | The file's name. The bridge keeps letters, digits, `.`, `_` and `-` of it and puts a timestamp and 4 random characters in front; it never sets or changes the extension and never looks at the bytes |
| `size` | `number` | The file's size in bytes: a whole number from 1 to `bridge.bigUploads.max` |
| `sha256` | `string?` | The file's SHA-256, 64 hex characters, when the client knows it: `finish` refuses a file that doesn't match |
| `pane` | `string?` | Where the file goes: the agent's worktree, as for [`files.upload`](#files-upload-to-the-bridge) (`.grove/attachments/`) |
| `grove`, `repo`, `folder` | `string?` | Instead of `pane`, a worktree as [`grove.do`](#grove-actions) names its row |

With none of `pane`, `grove`, `repo` and `folder`, the file goes in the bridge's upload folder, like `POST /upload`. The destination is checked here, and again at `finish` (a worktree removed in between is refused then). Only a worktree on a grove's board can be written to, as for `files.upload`; a WSL grove's file is written inside WSL. A worktree on another machine is that machine's bridge's: a client starts the upload there.

`200`: `{"id": string, "name": string, "size": number, "offset": 0, "chunk": number, "expires": number, "done": false}`. `id` is 32 hex characters that only this bridge and this client know, and only the login that started the upload can use it (another login gets `404`). `chunk` is the most bytes one `PUT` may carry. `expires` is when (milliseconds since 1970) an unfinished upload is removed; every chunk that brings bytes moves it a day on, even one cut short. The bridge also removes expired uploads on its own (when it starts, every hour, and before it accepts a new one), so an abandoned upload stops counting against the total.

Refusals, each `{"error": string}`:

| Status | `error` |
| --- | --- |
| `400` | `That isn't a JSON object.`, `name is a text.`, `size is a whole number of bytes, at least 1.`, `sha256 is 64 hex characters.`, the destination's, as for `files.upload`: `no such pane`, `That pane isn't in a worktree on the board.`, `That worktree isn't on the board.`, `Which grove? This bridge serves more than one.` |
| `403` | an `Origin` the bridge doesn't trust |
| `413` | `That file is over <max>.` (`<max>` like `1 GiB`) |
| `429` | `Too many unfinished uploads: finish or cancel one.` (the unfinished uploads' sizes together, with this one, are over the bridge's total) |
| `507` | `Not enough free disk space for that file.` (the disk would be left with less than the bridge's reserve; nothing is written) |

### `GET /upload/big`

`?id=<id>`. How far an upload got: `200`, `{"id": string, "name": string, "size": number, "offset": number, "chunk": number, "expires": number, "done": boolean}`. `offset` is the number of bytes the bridge has, read from the file on disk, so it is right after a restart. `done` is false until the upload was finished, then true (`finish` answers again, see below). `404`: `No such upload (it may have expired).`

### `PUT /upload/big`

`?id=<id>`: one chunk. The body is the bytes as they are (not multipart); `Content-Length` is needed; header `Upload-Offset: <n>` says where the chunk starts and must be the upload's current `offset`: a chunk is never written anywhere else, so a repeated or reordered chunk can't damage the file.

`200`: `{"offset": number}`, the new offset. Refusals, each `{"error": string}`:

| Status | `error` |
| --- | --- |
| `400` | `Upload-Offset is a whole number of bytes.` |
| `403` | an `Origin` the bridge doesn't trust |
| `404` | `No such upload (it may have expired).` (also an id that isn't 32 hex characters, and another login's upload) |
| `409` | `That chunk doesn't start where the upload is.` `Another chunk of this upload is still being written.` or `That upload is being finished.`, with `offset`: the bridge's current offset; resend from there. |
| `410` | `That upload is finished.` |
| `411` | `Content-Length is needed.` |
| `413` | `That chunk is over <chunk> bytes.`, or `That chunk goes past the end of the file.` |

A connection that drops in a chunk keeps the bytes that arrived; ask `GET /upload/big` and continue from `offset`.

### `POST /upload/big/finish`

`?id=<id>`, no body. Checks that the upload has all `size` bytes and, when `sha256` was given, that it matches; then puts the file under its name (never over an existing file; mode `0600`, never executable) and removes the upload's staging files.

`200`: `{"path": string, "name": string, "bytes": number, "image": boolean}` as for `POST /upload`, and for a worktree also `relative` (`.grove/attachments/<name>`), `grove`, `repo` and `folder` as in [`files.uploaded`](#files-uploaded-from-the-bridge). `path` is where it is, as the agent's machine names it: put `@<path>` in a [`send`](#send-to-the-bridge). The same answer is given again if `finish` is repeated within a day (a lost answer is not a lost file), and a `finish` repeated while the first still runs waits for it and gets its answer. `finish` of a big file can take a while (it hashes the file and moves it, perhaps through `wsl.exe`): the bridge doesn't cut the request off, so a client waits for it.

Refusals, each `{"error": string}`: `403` (as above); `404` (as above); `409` `That upload isn't all there yet.` with `offset`; `422` `That file's SHA-256 isn't the one it was started with.` (the upload is removed: start again); `400` the destination's refusals, as for `files.upload` (`That worktree's folder isn't there.`, `This worktree's .grove isn't a folder: nothing was saved.`); the upload is kept: a client finishes again once the destination is there, or cancels it.

### `DELETE /upload/big`

`?id=<id>`. Cancels an upload and removes its bytes: `200`, `{"ok": true}` (also for an upload that is already gone). Cancelling while a chunk or a `finish` is running stops it (a chunk at once, even while it waits for the client's bytes; a `finish` between hashing and placing) and the bridge removes the bytes as it ends; that chunk's request gets `404`. The answer comes only when the bytes are gone, so a `DELETE` during a long `finish` waits for it (the bridge sets no idle timeout on it): a client sets its own timeout to match. A `finish` that had already placed the file keeps it. `500` `The upload couldn't be removed: <why>`: the files are still there, and are removed a day after the last chunk. A finished upload's file is not touched.

**Limits** (the bridge's settings, `bridge/README.md`): per file `bridge.bigUploads.max` (default 1 GiB; `GM_BIG_UPLOAD_MAX`, `0` turns big uploads off); all unfinished uploads together (default 4 GiB); a reserve of free disk space that an upload may not use (default 1 GiB). Unfinished uploads are removed a day after their last chunk; finished files follow the 7-day rule of the upload folder. From a page on a trusted origin the answers carry the CORS headers of `POST /upload`, and on these paths only also the methods `GET`, `PUT` and `DELETE` and the header `upload-offset`; every other endpoint keeps the methods and headers it had. Staging files are never served by [`GET /file`](#get-file), whatever their name or the link or `..` that leads to them.

### `GET /healthz`

`200`, `{"ok": true, "herdr": boolean}`: the bridge is up, and whether its own herdr answers. Cheap; a client can poll it to show a bridge's health without opening a WebSocket.

### `GET /info`

`200`, the [`bridge`](#bridge-from-the-bridge) message's `bridge` object as plain JSON: who the bridge is, its herdr and each grove's health, without opening a WebSocket.

### `POST /mcp`

*Provided by the `mcp` extension.* [MCP's Streamable HTTP](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports#streamable-http), protocol versions `2025-06-18`, `2025-03-26` and `2024-11-05`. Query on the `initialize` request: `access=read` (the default) or `access=act` ([the permission level](#mcp)).

*(`POST`, `GET` and `DELETE` on the one path.)*

- `POST`: one JSON-RPC message (or a batch). `initialize` makes a session: `200`, the result, and the header `Mcp-Session-Id` that every later request carries. A request is answered `200` `application/json`; a notification, `202`. Methods: `initialize`, `ping`, `tools/list`, `tools/call`, `logging/setLevel`. No `Mcp-Session-Id`: `400`; one the bridge doesn't know (ended, idle for an hour, or another login's): `404`. `access` not `read` or `act`: `400`; `act` when `GM_MCP_ACCESS=read`: `403`.
- `GET` with `Accept: text/event-stream`: the session's stream of [events](#mcp) as `notifications/message`, kept alive with comments; one at a time (a new one replaces the old). Without that header: `406`.
- `DELETE`: ends the session (`200`; `404` if unknown).
- Any other method: `405`.

### `GET /share/prompt`

*Provided by the `share` extension.* A [prompt link](#share-links) opened in a browser, for the bridge's allowed logins: `200`, a page with the checked draft and a button opening its `grove-mobile://` form; `400`, the same page saying why the link isn't good. It sends nothing.

### `GET /share/watch`

*Provided by the `share` extension, while `GM_SHARE_WATCH=on`.* A [watch link](#share-links)'s viewer page, for any tailnet login: it reads its token from its own fragment and uses the two paths below. Served with a strict `Content-Security-Policy`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`. With watch links off, this path and the two below are what they were (`403` for a login not allowed).

### `GET /share/watch/events`

*Provided by the `share` extension.* Header `X-Share-Token: <token>`. `200`, `text/event-stream`: one JSON object per `data:` line, kept alive with comments. `{"type":"hello","machine","grove","repo","folder","expires"}` first; then `{"type":"chat","reset","items","removed?"}` (`ChatItem`s, as in [`chat`](#chat-from-the-bridge)), `{"type":"agent","status","agent?"}`, `{"type":"waiting","reason"}` (no agent or no conversation yet), `{"type":"message","id","state"}` (what became of this viewer's message), and `{"type":"end","reason"}` before the stream closes (revoked, expired, the bridge stopping). `404` `{"error"}`: no such link (revoked, expired, mistyped); `403`: made for another login; `429`: 20 viewers already.

### `POST /share/watch/message`

*Provided by the `share` extension.* Header `X-Share-Token`, body `{"text": string}`. `202` `{"id", "state"}`: waiting for the owner. `400` (empty, over 2,000 characters, not JSON), `404`, `403` as above, `413` (over 16 KB), `429` (3 waiting already).

### `POST /review/webhook`

*Provided by the `review` extension, only when `GM_REVIEW_WEBHOOK_SECRET` is set.* GitHub's `check_run` webhook, sent when someone presses **Run full review** on the review bot's check run. **The one path a bridge serves with no tailnet login**: it answers before the login and Origin checks, because GitHub is not on the tailnet (expose just this path, for example with `tailscale funnel --set-path /review/webhook <port>`; never the whole bridge). Its only guard is the `X-Hub-Signature-256` header, an HMAC-SHA256 of the raw body made with the App's webhook secret, which must equal `GM_REVIEW_WEBHOOK_SECRET`.

- `POST` only (`405`); a body over 64 KB is `413`; a missing or wrong signature, or no secret, is `401` and nothing runs.
- Any event but `check_run` is `204` and dropped (GitHub's `ping` too). A `check_run` runs `grove review-press --webhook`, which verifies the signature again, checks the repo is one grove works with and has `autoReview` and `autoReviewTiers`, the PR is open and still at the head the button was on, then adds the `full-review` label. `202` whatever grove decided; its reason is in the bridge's log.

### `GET /app-release`

*Provided by the `mobile` extension (`bridge.extensions` lists `"mobile"`).* Latest Android APK release metadata from GitHub Releases (read with the bridge's `gh` login, so phones on the tailnet can check for updates even when the repository is private). Cached for 5 minutes per channel.

- Query: `channel=stable|edge` (defaults to the bridge's own `channel`), `refresh=1` (bypass cache).
- `200`: `{"tag": string, "version": string, "channel": "stable" | "edge", "prerelease": boolean, "publishedAt": string, "htmlUrl": string, "assetName": string, "size": number, "sha256": string, "apkPath": string}` with `Cache-Control: no-store`. `sha256` is empty when the release has no `.sha256` asset; `apkPath` is `/app-release/apk?channel=<channel>`.
- `404`: `{"error": string}` when no matching release with an APK exists; `502`: `{"error": string}` when `gh` fails.

### `GET /app-release/apk`

*Provided by the `mobile` extension.* Streams the latest Android APK asset for the requested channel (`?channel=stable|edge`, defaulting to the bridge's own `channel`; `?refresh=1` bypasses the metadata cache), using the bridge's `gh` login.

- `200`: `Content-Type: application/vnd.android.package-archive`, `Content-Disposition: attachment; filename="<assetName>"`, `Cache-Control: no-store`.
- `404`: no matching release found; `502`: download failed.

### `GET /file`

*Provided by the `mobile` extension (`bridge.extensions` lists `"mobile"`).* Serves an image or HTML file an agent wrote to disk, from allowed roots only, so the phone can render screenshots, charts, and HTML inline.

- Query: `path` (required; absolute path or relative to the pane's worktree), `pane` (optional pane id; required when serving a file inside a pane's worktree or a relative path).
- Allowed roots: the named `pane`'s worktree (from `groves.worktree` for the pane's workspace) and the bridge's uploads folder (`GM_UPLOAD_DIR`, `~/.cache/grove-mobile/uploads`). Symlinks and `..` are resolved before checking; anything outside the allowed roots is refused.
- Never served: `.env`, `.env.*`, `*.local.json`, anything inside `.git/`, or anything inside the secrets broker (`GM_SECRETS_DIR`), vault (`GM_VAULT_DIR`), service-account token (`GM_SECRETS_TOKEN_FILE`), notification state (`GM_NOTIFY_DIR`), or FCM key (`GM_FCM_KEY_FILE`) paths.
- Allowed types: PNG, JPEG, GIF, WebP, BMP, SVG (`image/svg+xml`), and UTF-8 HTML (`.html`, `.htm`, `text/html; charset=utf-8`), sniffed by content and extension. Size cap: 10 MB (10,485,760 bytes).
- Auth, Origin, and CORS: same Tailscale identity (`401`/`403`) and `Origin` checks (`403`) as `/upload`. Trusted origins (`GM_TRUSTED_ORIGINS`) receive CORS headers on `GET` and `204` on `OPTIONS /file`.
- Audit: every file served logs one line with the user, resolved path, media type, byte count, and pane (never file content).
- `200`: file bytes with `Content-Type`, `Content-Length`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, and for HTML/SVG `Content-Security-Policy: sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:` and `Referrer-Policy: no-referrer`.
- Error JSON (`{"error": string}`): `400` (missing/invalid `path`, or relative `path` without `pane`), `403` (outside allowed roots, symlink escape, secrets/internal file, non-regular file), `404` (unknown `pane` or missing file inside an allowed root), `413` (over 10 MB), `415` (unsupported file type or empty file).

### `GET /` and every other path

A web app's files, from the folder `GM_WEB_ROOT` names (`/` is `/index.html`), sent with `Cache-Control: no-cache`; `404`, `Not found` for anything else. A native client needs none of them. A bridge with no `GM_WEB_ROOT`, or started with `GM_SERVE_WEB=0`, is the API only: these paths are `404`, `This bridge serves the API only.`

## Versioning

**Unknown is ignored.** A client ignores message types and fields it doesn't know, and a bridge answers a type it doesn't know with `error` `unknown message <t>`. That's what lets the bridge and its clients update at different times: the bridge only adds, and a client that sees `unknown message` knows the bridge is older than it and hides that feature (the web app says "The bridge on your computer is older than this app").

**Changes are additive.** New messages and new fields can appear; existing ones keep their meaning and type. A field documented as optional may be missing; one documented as required is always there. **The protocol number** is `bridge.protocol` in the first message, [`bridge`](#bridge-from-the-bridge). `1` is everything in this file. `bridge.extensions` says which optional messages a bridge has. A bridge whose first message isn't `bridge` is older than 1: a client that needs `bridge` (to show health, or to talk to several bridges) says that bridge is too old instead of half-using it. Additive changes keep the number. A breaking change is avoided by giving the new meaning a new message or field name; if one ever can't be avoided, the number goes up, this file says what each number means, and the PR that makes the change says so in its title.

**Where versions come from:**
- **The bridge's build**: `version` in `session` (the first one, and `refresh`'s answer) and `version`. It is the short git commit the bridge runs from (`dev` or `unknown` when it can't tell). It names a build, not a protocol: use it to show what runs and to notice an update, never to switch features on (ask, and handle `unknown message`, instead).
- **herdr's version**: `view.version` in `session` for the bridge's own herdr; each herdr's in `view.herdrs[].version`.
- **Each grove's**: grove's own JSON has contract versions too. A grove lists the ones it speaks in its board's `grove` object (`contracts`); the bridge reads board 1 and epic 1, and a grove that speaks another board version reaches the app as `unsupported` (another epic version: `epics` not available), with the reason. A client acts only on what they mean, `GroveInfo.unsupported` and `features`; `GroveInfo.version` and `contracts` are there to show (a health screen), never to switch on.

## Errors and edge cases

- **Disconnects.** The bridge drops the connection when it restarts (after an update, or a crash under a supervisor) or the network goes. Reconnect with backoff (the web app waits 0.5 s, doubling to 8 s), then ask for everything again: the first `session` comes by itself; send `grove.watch`, and `watch` or `chat` for an open pane. The bridge stops a connection's watch, chat and board subscription when it closes.
- **herdr unavailable.** For the bridge's own herdr, `session` comes with `connected: false`, `error`, and its last known panes; typing into one then fails with herdr's error. A grove's own herdr that can't be reached (no WSL, no `python3` in it, herdr not running there) takes its panes out of `session`, shows `connected: false` and `error` in `herdrs`, and its grove's `herdrError` says why; its rows stay on the board. The bridge keeps trying (the relay every few seconds) and sends `session` again when a herdr is back.
- **A grove unavailable.** Its `GroveInfo.error` says why, and the others' rows keep coming. An `unsupported` grove is answering, in a contract this bridge doesn't read: updating the bridge or grove fixes it, not retrying. With every grove failing, `grove` has `board: null` and `error`. Ticket and repo reads report each grove's failure in `errors` / `error`.
- **A pane that goes away.** A watched pane ends with `closed`; an open chat with `chat.unavailable` (`The pane closed.`); `send`, `keys` and `choose` answer `no such pane`.
- **Limits.** `send` text up to 65,536 characters; `keys` 1 to 32; space names 1 to 80 characters; uploads 25 MB (`POST /upload`), attachments 10 MB (`files.upload`), big uploads `bridge.bigUploads.max` (1 GiB by default); a chat opens with at most its last 400 items; a tool's detail and result are cut at 6,000 characters; `grove.result`'s `out` at the last 1,500. There are no rate limits, but every `grove.do` runs a real command and every forced read asks GitHub and Jira: don't send them in loops.
- **Slow answers.** grove actions can take minutes; the bridge gives up on a grove command after 45 s by default, and up to 5 minutes for those that clone or install (`add-repo`, starting work). Reads (`tickets.list`, `repos.list`, `epic.get`) can take several seconds.
- **Several clients.** Two phones, or a phone and a desktop browser, each have their own connection and see the same session and board. Actions from either run in the same grove; there are no locks, as there are none at the desktop.

## Building a client

The least a client does to show the board and open a pane, in order:

1. **Connect** to `wss://<machine>.<tailnet>.ts.net/ws` from a device on the tailnet, logged in as an allowed user. No `Origin`, the bridge's own, or one in its `GM_TRUSTED_ORIGINS`. A `401` or `403` on the upgrade means not through Tailscale, not allowed, or an untrusted origin: say so rather than retrying fast.
2. **Read `bridge`**, the first message: its name, `protocol` (1 or more; no `bridge` first means an older bridge), herdr and groves. Then **`session`**: keep `version`, show `view.panes` (or `view.error` when `connected` is false). Replace the view with every later `session`.
3. **Send `{"t":"grove.watch"}`** and draw each `grove`: `groves` for names and badges, `board.rows` grouped by `state`, `needsYou` first. A row's panes are those with `workspace_id === row.workspace`.
4. **Open a pane:** for a pane with `chat: true`, send `{"t":"chat","pane":id}` and apply `chat` messages (`reset` replaces, else upsert by `id` and drop `removed`), showing `prompt` cards and answering them with `choose`. For any pane, `{"t":"watch","pane":id,"cols":c,"rows":r}` and write each `frame`'s base64 `bytes` into a terminal emulator (reset first when `full`).
5. **Type:** `send` with `text` and `submit: true`, `keys` for the keys a phone keyboard lacks. Match `ok` / `error` by `id`.
6. **Leave the pane:** `unwatch` and `unchat`.
7. **Act:** `grove.do` with the row's `grove`, `repo` and `folder`; show `grove.result`'s `out`.
8. **On disconnect**, reconnect with backoff and repeat 2, 3 and 4 for what was open.

**Several bridges:** do all of this on one connection per bridge, each reconnecting on its own; key everything by (bridge address, id), and send each message to the bridge its pane or grove came from, with that bridge's own id. A bridge whose connection is down keeps its groves listed as offline (with when it was last heard from), its rows and panes gone until it is back. grove-mobile's `web/bridges.js` does exactly this, and merges every bridge's `session`, `grove`, `tickets` and `repos` into one of each.

Ignore every message and field you don't know.
