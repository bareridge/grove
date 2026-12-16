"""One connection to one bridge, speaking Bridge Protocol v1 (docs/bridge-protocol.md).

    async with BridgeClient.connect("wss://box.example.ts.net/ws") as bridge:
        print(bridge.info["name"], [g["id"] for g in bridge.info["groves"]])
        await bridge.grove_watch()
        async for msg in bridge:          # every message, after the client has kept its state
            if msg["t"] == "grove":
                print(len(bridge.board["rows"]), "worktrees")

The client keeps the latest `bridge`, `session` and `grove` it was sent (info, session,
groves, board), matches answers to requests (by `id`, or by the answer's own type for
reads such as `tickets.list`), and hands every message on, to `async for` and to the
handlers added with on(). Unknown message types and fields are passed on untouched, never
rejected: the protocol only adds.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Union

from .errors import BridgeError, ConnectionLost, Refused, TooOld, Unanswered

PROTOCOL = 1
OPEN_TIMEOUT = 10.0
READ_TIMEOUT = 30.0
TYPE_TIMEOUT = 20.0
#: grove.do can clone a repo or install dependencies: the bridge allows up to 5 minutes.
ACTION_TIMEOUT = 330.0
#: A plugin action may take up to 15 s.
PLUGIN_TIMEOUT = 30.0
#: A files.upload carries up to 10 MB, which a slow link takes a while to send.
UPLOAD_TIMEOUT = 120.0
#: Frames are a pane's whole screen at most, but the board of a big grove is not small.
MAX_SIZE = 16 * 1024 * 1024
#: Messages kept for `async for` that nobody has read yet; past this the oldest go.
QUEUE_SIZE = 1000

KEY_RE = re.compile(
    r"^((ctrl|alt|shift)\+)*([a-z0-9]|enter|esc|tab|up|down|left|right|backspace|delete|pageup|pagedown|home|end|space|f[0-9]{1,2})$"
)

Message = Dict[str, Any]
Handler = Callable[[Message], Union[None, Awaitable[None]]]
Connect = Callable[[str], Any]


def valid_key(key: object) -> bool:
    """A key the bridge's `keys` message takes: `ctrl+c`, `shift+tab`, `f12`, `enter`, ..."""
    return isinstance(key, str) and bool(KEY_RE.match(key))


def frame_bytes(msg: Message) -> bytes:
    """A `frame` message's ANSI bytes, to write to a terminal emulator (reset it first when msg["full"])."""
    return base64.b64decode(msg.get("bytes") or "")


def default_connect(url: str):
    """websockets.connect with the settings a bridge connection wants; imported only when used."""
    import websockets

    return websockets.connect(url, open_timeout=OPEN_TIMEOUT, ping_interval=20, ping_timeout=20, max_size=MAX_SIZE, close_timeout=2)


def refusal(e: BaseException) -> Optional[Refused]:
    """A Refused for a connection the bridge turned away (a 401 or 403 upgrade), else None."""
    response = getattr(e, "response", None)
    code = getattr(response, "status_code", None) or getattr(e, "status_code", None)
    if code not in (401, 403):
        return None
    body = getattr(response, "body", b"") or b""
    text = body.decode("utf-8", "replace").strip() if isinstance(body, (bytes, bytearray)) else str(body)
    hint = "not through tailscale serve, or this login is not allowed there" if code == 401 else "this login or origin is not allowed there"
    return Refused(code, text or hint)


class BridgeClient:
    """A connected bridge. Make one with `BridgeClient.connect(url)` (an async context manager)
    or `await BridgeClient.open(url)`, then `close()` it."""

    def __init__(self, ws, first: Message):
        self.ws = ws
        #: The `bridge` object: protocol, name, machine, version, channel, herdr, groves, extensions.
        self.info: Message = {}
        #: The latest `session` view: connected, panes, herdrs, ...
        self.session: Message = {}
        #: The latest `grove` message's groves and board (None until one comes, or when no grove could be read).
        self.groves: List[Message] = []
        self.board: Optional[Message] = None
        self.board_error = ""
        #: The bridge's build, from the first `session` and every `version`.
        self.version = ""
        self.closed = False
        self._handlers: Dict[str, List[Handler]] = {}
        self._waiting: Dict[str, asyncio.Future] = {}
        self._expecting: Dict[str, List[asyncio.Future]] = {}
        self._queue: "asyncio.Queue[Optional[Message]]" = asyncio.Queue(QUEUE_SIZE)
        self._next_id = 0
        self._take(first)
        self._reader = asyncio.ensure_future(self._read())

    # --- connecting -------------------------------------------------------------

    @classmethod
    async def open(cls, url: str, *, connect: Optional[Connect] = None, open_timeout: float = OPEN_TIMEOUT) -> "BridgeClient":
        """Connects, and checks the first message is `bridge` with protocol 1 or newer.
        Raises Refused (401 / 403), TooOld, or the connection's own error (offline)."""
        try:
            ws = await (connect or default_connect)(url)
        except Exception as e:  # noqa: BLE001 - turned away, or not reached
            refused = refusal(e)
            if refused:
                raise refused from e
            raise
        try:
            first = json.loads(await asyncio.wait_for(ws.recv(), open_timeout))
            if not isinstance(first, dict) or first.get("t") != "bridge" or not isinstance(first.get("bridge"), dict):
                raise TooOld("the bridge's first message isn't `bridge`: it is older than protocol 1")
            protocol = first["bridge"].get("protocol")
            if not isinstance(protocol, int) or protocol < PROTOCOL:
                raise TooOld(f"the bridge speaks protocol {protocol!r}, not {PROTOCOL}")
        except BaseException:
            await ws.close()
            raise
        return cls(ws, first)

    @classmethod
    def connect(cls, url: str, **kw) -> "_Connecting":
        return _Connecting(cls, url, kw)

    async def close(self) -> None:
        self.closed = True
        await self.ws.close()
        try:
            await self._reader
        except Exception:  # noqa: BLE001 - it ended with the connection, which is the point
            pass

    async def wait_closed(self) -> None:
        """Returns when the connection ends, for whatever reason."""
        try:
            await asyncio.shield(self._reader)
        except Exception:  # noqa: BLE001
            pass

    # --- receiving ----------------------------------------------------------------

    def on(self, t: str, handler: Handler) -> Callable[[], None]:
        """Calls handler(msg) for every message of type t ("*" for every message). Returns a remover."""
        self._handlers.setdefault(t, []).append(handler)

        def remove() -> None:
            if handler in self._handlers.get(t, []):
                self._handlers[t].remove(handler)

        return remove

    def has_extension(self, name: str) -> bool:
        """The bridge runs that extension ("mobile"). A bridge from before extensions ran mobile."""
        ext = self.info.get("extensions")
        return name == "mobile" if ext is None else name in ext

    def _queue_put(self, msg: Optional[Message]) -> None:
        if self._queue.full():
            self._queue.get_nowait()  # nobody is reading: the oldest goes
        self._queue.put_nowait(msg)

    def __aiter__(self) -> AsyncIterator[Message]:
        return self._messages()

    async def _messages(self) -> AsyncIterator[Message]:
        while True:
            msg = await self._queue.get()
            if msg is None:
                return
            yield msg

    async def _read(self) -> None:
        why = "the bridge closed the connection"
        try:
            async for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                self._take(msg)
                for h in [*self._handlers.get(msg.get("t"), []), *self._handlers.get("*", [])]:
                    r = h(msg)
                    if asyncio.iscoroutine(r):
                        await r
        except Exception as e:  # noqa: BLE001 - the connection dropped
            why = str(e) or type(e).__name__
        finally:
            self.closed = True
            self._drop(ConnectionLost(why))
            self._queue_put(None)

    def _take(self, msg: Message) -> None:
        """Keeps what the client holds current, answers what waits, and queues the message."""
        t = msg.get("t")
        if t == "bridge" and isinstance(msg.get("bridge"), dict):
            self.info = msg["bridge"]
        elif t == "session" and isinstance(msg.get("view"), dict):
            self.session = msg["view"]
            if isinstance(msg.get("version"), str):
                self.version = msg["version"]
        elif t == "grove":
            self.groves = [g for g in msg.get("groves") or [] if isinstance(g, dict)]
            board = msg.get("board")
            self.board = board if isinstance(board, dict) else None
            self.board_error = str(msg.get("error") or "")
        elif t == "version" and isinstance(msg.get("version"), str):
            self.version = msg["version"]
        rid = msg.get("id")
        if rid is not None and t in ("ok", "error", "grove.result", "plugin.result", "files.uploaded"):
            fut = self._waiting.pop(str(rid), None)
            if fut and not fut.done():
                fut.set_result(msg)
        elif t in self._expecting:
            for fut in self._expecting.pop(t):
                if not fut.done():
                    fut.set_result(msg)
        self._queue_put(msg)

    def _drop(self, e: Exception) -> None:
        for fut in [*self._waiting.values(), *(f for fs in self._expecting.values() for f in fs)]:
            if not fut.done():
                fut.set_exception(e)
        self._waiting.clear()
        self._expecting.clear()

    # --- sending --------------------------------------------------------------------

    async def send(self, msg: Message) -> None:
        """Sends one message as it is; nothing waits for an answer."""
        if self.closed:
            raise ConnectionLost("the connection is closed")
        await self.ws.send(json.dumps(msg))

    async def request(self, msg: Message, timeout: float = READ_TIMEOUT) -> Message:
        """Sends msg with an id of its own and returns the answer that echoes it (`ok`,
        `grove.result`, ...). An `error` answer is returned too, not raised: see ask()."""
        self._next_id += 1
        rid = f"py-{self._next_id}"
        fut = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        try:
            await self.send({**msg, "id": rid})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise Unanswered(f"no answer to {msg.get('t')} in {timeout:g}s") from None
        finally:
            self._waiting.pop(rid, None)

    async def ask(self, msg: Message, timeout: float = READ_TIMEOUT) -> Message:
        """request(), raising BridgeError when the answer is `error`."""
        answer = await self.request(msg, timeout)
        if answer.get("t") == "error":
            raise BridgeError(str(answer.get("message", "")))
        return answer

    async def read(self, msg: Message, answer: str, timeout: float = READ_TIMEOUT) -> Message:
        """A read the bridge answers with a message of its own type (repos.list: repos)."""
        fut = asyncio.get_running_loop().create_future()
        self._expecting.setdefault(answer, []).append(fut)
        try:
            await self.send(msg)
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise Unanswered(f"no {answer} in answer to {msg.get('t')} in {timeout:g}s") from None

    # --- the bridge, sessions and panes ---------------------------------------------

    async def bridge_get(self) -> Message:
        return (await self.read({"t": "bridge.get"}, "bridge"))["bridge"]

    async def refresh(self) -> Message:
        """Reads every herdr now; returns the session view."""
        return (await self.read({"t": "refresh"}, "session"))["view"]

    @property
    def panes(self) -> List[Message]:
        return [p for p in self.session.get("panes") or [] if isinstance(p, dict)]

    def pane(self, pane_id: str) -> Optional[Message]:
        return next((p for p in self.panes if p.get("pane_id") == pane_id), None)

    def panes_of(self, workspace: Optional[str]) -> List[Message]:
        """A board row's panes (its `workspace` is their `workspace_id`), agents first, the most urgent first."""
        if not workspace:
            return []
        rank = ("blocked", "done", "working", "idle", "unknown")
        found = [p for p in self.panes if p.get("workspace_id") == workspace]
        return sorted(found, key=lambda p: (not p.get("agent"), rank.index(p["status"]) if p.get("status") in rank else len(rank)))

    async def watch(self, pane: str, cols: Optional[int] = None, rows: Optional[int] = None) -> None:
        """Streams a pane: `frame` messages follow (see frames()), until `closed`."""
        msg: Message = {"t": "watch", "pane": pane}
        if cols:
            msg["cols"] = cols
        if rows:
            msg["rows"] = rows
        await self.send(msg)

    async def unwatch(self) -> None:
        await self.send({"t": "unwatch"})

    async def send_text(self, pane: str, text: str, *, submit: bool = False, clear: bool = False, once: Optional[str] = None) -> Message:
        """Types text into a pane. Returns the `ok` (with `duplicate` for a `once` key already typed)."""
        msg: Message = {"t": "send", "pane": pane, "text": text}
        if submit:
            msg["submit"] = True
        if clear:
            msg["clear"] = True
        if once:
            msg["once"] = once
        return await self.ask(msg, TYPE_TIMEOUT)

    async def press(self, pane: str, keys: List[str]) -> None:
        """Presses keys in a pane, in order (1 to 32 of them, as valid_key() takes)."""
        bad = [k for k in keys if not valid_key(k)]
        if bad or not 1 <= len(keys) <= 32:
            raise ValueError(f"keys the bridge doesn't take: {bad or len(keys)}")
        await self.ask({"t": "keys", "pane": pane, "keys": keys}, TYPE_TIMEOUT)

    async def choose(self, pane: str, index: int, label: Optional[str] = None) -> None:
        """Picks option `index` of a blocked pane's dialog (a `prompt`)."""
        msg: Message = {"t": "choose", "pane": pane, "index": index}
        if label is not None:
            msg["label"] = label
        await self.ask(msg, TYPE_TIMEOUT)

    async def upload_file(
        self,
        data: bytes,
        name: str,
        *,
        pane: Optional[str] = None,
        grove: Optional[str] = None,
        repo: Optional[str] = None,
        folder: Optional[str] = None,
    ) -> Message:
        """Saves a file (up to 10 MB: an image, a PDF or text) in an agent's worktree, its
        .grove/attachments/, named by the agent's pane or by its board row (grove, repo, folder).
        Returns `files.uploaded`: put f"@{answer['path']}" in a send_text. BridgeError on `error`."""
        msg: Message = {"t": "files.upload", "name": name, "data": base64.b64encode(data).decode("ascii")}
        if pane is not None:
            msg["pane"] = pane
        elif repo is not None and folder is not None:
            msg.update({"repo": repo, "folder": folder})
            if grove is not None:
                msg["grove"] = grove
        else:
            raise ValueError("upload_file needs a pane, or a repo and a folder")
        return await self.ask(msg, UPLOAD_TIMEOUT)

    async def chat(self, pane: str) -> None:
        """Opens a pane's chat: `chat`, `chat.unavailable`, `prompt` and `status` messages follow."""
        await self.send({"t": "chat", "pane": pane})

    async def unchat(self) -> None:
        await self.send({"t": "unchat"})

    async def commands(self, pane: str) -> List[Message]:
        return (await self.read({"t": "commands", "pane": pane}, "commands")).get("commands") or []

    async def space_create(self, label: str, cwd: Optional[str] = None) -> None:
        msg: Message = {"t": "space.create", "label": label}
        if cwd:
            msg["cwd"] = cwd
        await self.ask(msg)

    async def space_rename(self, space: str, label: str) -> None:
        await self.ask({"t": "space.rename", "space": space, "label": label})

    async def space_close(self, space: str) -> None:
        await self.ask({"t": "space.close", "space": space})

    # --- groves -----------------------------------------------------------------------

    async def grove_watch(self) -> None:
        """Subscribes to the board: `grove` messages follow (and keep groves and board current)."""
        await self.send({"t": "grove.watch"})

    async def grove_unwatch(self) -> None:
        await self.send({"t": "grove.unwatch"})

    async def grove_refresh(self) -> None:
        await self.send({"t": "grove.refresh"})

    @property
    def rows(self) -> List[Message]:
        return [r for r in (self.board or {}).get("rows") or [] if isinstance(r, dict)]

    def grove_info(self, grove: str) -> Message:
        return next((g for g in self.groves if g.get("id") == grove), {})

    async def grove_do(self, action: str, grove: Optional[str] = None, *, timeout: float = ACTION_TIMEOUT, **fields: Any) -> Message:
        """Runs a grove action there. Returns `grove.result` ({ok, out, ...}): grove's refusal is
        ok: False with its words in out, not an exception."""
        msg: Message = {"t": "grove.do", "action": action, **fields}
        if grove is not None:
            msg["grove"] = grove
        answer = await self.request(msg, timeout)
        if answer.get("t") == "error":
            return {"t": "grove.result", "action": action, "grove": grove, "ok": False, "out": str(answer.get("message", ""))}
        return answer

    async def plugin_do(self, plugin: str, action: str, grove: Optional[str] = None, *, row: Optional[str] = None, args: Optional[Dict[str, str]] = None) -> Message:
        msg: Message = {"t": "plugin.do", "plugin": plugin, "action": action}
        if grove is not None:
            msg["grove"] = grove
        if row is not None:
            msg["row"] = row
        if args:
            msg["args"] = args
        return await self.request(msg, PLUGIN_TIMEOUT)

    async def epic(self, epic: str, grove: Optional[str] = None, *, force: bool = False) -> Message:
        """An epic's plan. Raises BridgeError with the bridge's reason when there is none."""
        msg: Message = {"t": "epic.get", "epic": epic}
        if grove is not None:
            msg["grove"] = grove
        if force:
            msg["force"] = True
        answer = await self.read(msg, "epic")
        if "plan" not in answer:
            raise BridgeError(str(answer.get("error", "no plan")))
        return answer["plan"]

    async def tickets(self, grove: Optional[str] = None, *, force: bool = False) -> Message:
        """{repos, tickets, errors}."""
        msg: Message = {"t": "tickets.list"}
        if grove is not None:
            msg["grove"] = grove
        if force:
            msg["force"] = True
        return await self.read(msg, "tickets", 60.0)

    async def usage_summary(self, days: Optional[int] = None, *, force: bool = False) -> Message:
        """This machine's usage (`usage`): tokens, cache hits and estimated cost by day, agent, model, repo and worktree.

        One bridge answers for its own machine; `merge_usage` adds several machines' answers up.
        """
        msg: Message = {"t": "usage.summary"}
        if days is not None:
            msg["days"] = days
        if force:
            msg["force"] = True
        return await self.read(msg, "usage", 60.0)

    async def repos(self, grove: Optional[str] = None, *, force: bool = False) -> Message:
        """{repos, error}."""
        msg: Message = {"t": "repos.list"}
        if grove is not None:
            msg["grove"] = grove
        if force:
            msg["force"] = True
        return await self.read(msg, "repos", 60.0)


class _Connecting:
    """`async with BridgeClient.connect(url) as bridge:`, or `bridge = await BridgeClient.connect(url)`."""

    def __init__(self, cls, url: str, kw: dict):
        self.cls, self.url, self.kw = cls, url, kw
        self.client: Optional[BridgeClient] = None

    def __await__(self):
        return self.cls.open(self.url, **self.kw).__await__()

    async def __aenter__(self) -> BridgeClient:
        self.client = await self.cls.open(self.url, **self.kw)
        return self.client

    async def __aexit__(self, *exc) -> None:
        if self.client:
            await self.client.close()
