# grove-bridge-client

A thin Python client for [Grove Bridge](../README.md): it connects to a machine's bridge at `wss://<machine>/ws` (`ws://` for local testing), speaks [Bridge Protocol v1](../docs/bridge-protocol.md), keeps the bridge's board, agent and pane state current, streams herdr pane output, and runs grove actions. The Grove TUI's linked machines (`bareridge/grove`) are built on it.

Python 3.9 or newer, asyncio, and one dependency: [`websockets`](https://websockets.readthedocs.io) 13 or newer.

## Install

Pin a release tag of this repository (see [Releases](../README.md#releases)):

```sh
uv add "grove-bridge-client @ git+https://github.com/bareridge/grove@v1.0.0#subdirectory=python"
# or
pip install "grove-bridge-client @ git+https://github.com/bareridge/grove@v1.0.0#subdirectory=python"
```

Add `[schema]` (`grove-bridge-client[schema] @ ...`) for message validation, which needs `jsonschema`.

## Use

```python
import asyncio
from grove_bridge_client import BridgeClient, bridge_url, frame_bytes

async def main():
    async with BridgeClient.connect(bridge_url("box.example.ts.net")) as bridge:
        print(bridge.info["name"], [g["id"] for g in bridge.info["groves"]])

        await bridge.grove_watch()                  # the board: `grove` messages keep bridge.board current
        async for msg in bridge:                    # every message, in order, after the client has taken it in
            if msg["t"] == "grove":
                break
        for row in bridge.rows:
            print(row["grove"], row["repo"], row["folder"], row["state"])

        row = bridge.rows[0]
        agent = next(iter(bridge.panes_of(row["workspace"])), None)   # its agent's pane, if one is open
        if agent:
            bridge.on("frame", lambda m: print(len(frame_bytes(m)), "bytes of screen"))
            await bridge.watch(agent["pane_id"], 100, 30)            # herdr's screen, streamed (read-only)
            await bridge.send_text(agent["pane_id"], "Run the tests", submit=True)
            await bridge.press(agent["pane_id"], ["esc"])

        result = await bridge.grove_do("open", row["grove"], repo=row["repo"], folder=row["folder"])
        print(result["ok"], result["out"])          # grove's words, or why it refused

asyncio.run(main())
```

What a `BridgeClient` keeps:

| Attribute | From | What |
| --- | --- | --- |
| `info` | `bridge` | Who the bridge is: `protocol`, `name`, `machine`, `version`, `herdr`, `groves`, `extensions` |
| `session`, `panes` | `session` | herdr's session view and its panes; `pane(id)`, `panes_of(workspace)` (a board row's panes, agents first) |
| `groves`, `board`, `rows`, `board_error` | `grove` | Every grove and the merged board, once `grove_watch()` has been sent; `grove_info(id)` |
| `version` | `session`, `version` | The bridge's build |

Asking:

| Method | Sends | Returns |
| --- | --- | --- |
| `grove_watch()`, `grove_unwatch()`, `grove_refresh()` | `grove.*` | nothing; `grove` messages follow |
| `grove_do(action, grove, **fields)` | `grove.do` | `grove.result`: `ok`, `out` (grove's refusal is `ok: False`, not an exception) |
| `plugin_do(plugin, action, grove, row=, args=)` | `plugin.do` | `plugin.result` |
| `epic(epic, grove)`, `tickets(grove)`, `repos(grove)` | `epic.get`, `tickets.list`, `repos.list` | the plan; `{repos, tickets, errors}`; `{repos, error}` |
| `usage_summary(days, force=)` | `usage.summary` | `usage`: this machine's tokens, cache hits and estimated cost. `merge_usage([a, b])` adds several machines' answers up, `cache_hit_rate(bucket)` works out the rate |
| `watch(pane, cols, rows)`, `unwatch()` | `watch`, `unwatch` | nothing; `frame`s follow (`frame_bytes(msg)` is the ANSI to write to a terminal emulator; reset it first when `msg["full"]`), until `closed` |
| `send_text(pane, text, submit=, clear=, once=)`, `press(pane, keys)`, `choose(pane, index, label)` | `send`, `keys`, `choose` | the `ok`; `BridgeError` on `error` |
| `upload_file(data, name, pane=)` or `(..., grove=, repo=, folder=)` | `files.upload` | `files.uploaded`: the file saved in the agent's worktree (`.grove/attachments/`), its `path` to put in a `send_text` as `@<path>`; `BridgeError` on `error` |
| `chat(pane)`, `unchat()`, `commands(pane)` | `chat`, `unchat`, `commands` | `chat` messages follow; the commands |
| `space_create(label, cwd)`, `space_rename(space, label)`, `space_close(space)` | `space.*` | the `ok` |
| `refresh()`, `bridge_get()` | `refresh`, `bridge.get` | the session view; the `bridge` object |
| `send(msg)`, `request(msg)`, `ask(msg)`, `read(msg, answer_type)` | anything | for messages without a helper: no answer; the answer echoing its `id`; the same, raising on `error`; the next message of that type |

`on(t, handler)` calls a handler for every message of a type (`"*"` for all), and returns a function that removes it. `has_extension("mobile")` says whether the bridge runs an [extension](../docs/bridge-protocol.md#extensions) before you send its messages.

**Unknown is ignored.** Messages and fields the client doesn't know are passed on as they came, never rejected: a newer bridge only adds.

### Staying connected

A `BridgeLink` keeps one bridge connected for as long as it runs: it reconnects with backoff (0.5 s doubling to 15 s), waits a minute after a refusal and five after a too-old bridge, and asks again for the board and the watched pane after each reconnect.

```python
from grove_bridge_client import BridgeLink

link = BridgeLink("wss://box.example.ts.net/ws", on_change=redraw)
task = asyncio.create_task(link.run())
# link.status: "connecting", "online", "offline", "refused" (a 401/403) or "too old"; link.error says why
# link.client: the BridgeClient while online, else None; link.online raises ConnectionLost saying how it is
await link.online.grove_do("close", "local", repo="app", folder="quick-Example")
link.stop(); await task
```

### Errors

All are `BridgeClientError`s: `Refused` (`status` 401 or 403: not through `tailscale serve`, or a login or origin the bridge doesn't allow), `TooOld` (no protocol 1), `ConnectionLost` (the connection ended while something waited), `Unanswered` (a timeout), `BridgeError` (the bridge answered `error`; show its message as is). A bridge that can't be reached raises the connection's own error (an `OSError`, a timeout).

### Authentication

The bridge's: it trusts the Tailscale login `tailscale serve` adds, so the machine running the client must be on the tailnet as a login the bridge allows. The client sends nothing but the connection, and no `Origin` (a native client needs none).

## Validating

`grove_bridge_client.schema` checks messages against the [protocol's JSON Schema](../protocol/v1/README.md), which ships in the package (needs the `schema` extra):

```python
from grove_bridge_client import schema

schema.validate_to_bridge({"t": "watch", "pane": "w1:p1"})      # raises ValueError when invalid
schema.validate_from_bridge(msg)
schema.validate_info(info)
schema.errors("to.keys", {"t": "keys", "id": 1, "pane": "w1:p1", "keys": ["CTRL+C"]})  # ["keys/0: ..."]
```

## Develop

```sh
cd python
uv run pytest            # the client, the link, the schema and fixtures, and a session with the real bridge
```

`tests/test_real_bridge.py` starts the daemon's own code over a fake herdr (`bun test/serve-fake-bridge.ts`), so it needs Bun and `bun install` at the repo's root; without them it is skipped. The packaged `bridge-protocol.schema.json` must equal `protocol/v1/`'s (a test says so): copy it over when the protocol changes.
