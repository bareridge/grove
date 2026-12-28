"""Linked machines: other machines' groves on grove tui's board, through the
grove bridge each one runs (bridge protocol 1: one WebSocket per machine, the
same host API grove-mobile speaks; no relay in between).

Which machines is the user's, never grove's: peers.local.json beside
repos.local.json (the pack's base clone; GROVE_PEERS names another file),
never committed:

    {"peers": [
      {"name": "Lab", "url": "wss://lab.example.ts.net/ws", "color": "#a07ce0"},
      {"name": "Desk", "url": "desk.example.ts.net:7341", "badge": "D", "groves": ["wsl"], "enabled": false}
    ]}

name     what the board calls it (1-24 characters, unique)
url      the bridge: wss://host[:port]/ws, ws:// for a test on loopback, an
         https:// address or a bare host[:port] (both mean wss://<it>/ws)
color    #rrggbb for its badge (optional: one is picked)
badge    the badge's text (optional: its name)
groves   only these of its groves' ids (optional: all), e.g. to leave out the
         grove that is this machine itself, served by its own bridge too
enabled  false keeps it listed but unlinked (optional: true)

Each enabled peer is a PeerLink: connected, it reads `bridge` first (a bridge
older than protocol 1 is said to be too old), keeps the `session` (panes) and
the `grove` board (grove.watch), and reconnects with backoff while the
machine is away; nothing is kept between connections. A refused upgrade (401,
403: not through tailscale serve, or a login the bridge does not allow) is
retried slowly, since retrying fast cannot fix it. Every request that changes
something carries an id and waits for its answer (grove.result, ok, error).

Textual is not imported here: grove_tui runs the links in its own event loop.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

PEERS_FILE = "peers.local.json"
PROTOCOL = 1
BACKOFF_FIRST, BACKOFF_MAX = 0.5, 15.0  # seconds: doubling while a machine is away
REFUSED_WAIT = 60.0                     # a 401/403 upgrade: only a change on that machine fixes it
TOO_OLD_WAIT = 300.0
OPEN_TIMEOUT = 10.0
ACTION_TIMEOUT = 330.0                  # grove.do: up to 5 minutes for what clones or installs
TYPE_TIMEOUT = 20.0                     # send, keys
PALETTE = ("#a07ce0", "#71b2c8", "#f0c040", "#7cc47c", "#e86246", "#6098e2")
NAME_RE = re.compile(r"^[^\s\0][^\0]{0,23}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
GROVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
# A key the bridge takes (the protocol's Keys and text), by Textual's name for it.
TEXTUAL_KEYS = {"escape": "esc", "enter": "enter", "tab": "tab", "up": "up", "down": "down", "left": "left",
                "right": "right", "backspace": "backspace", "delete": "delete", "pageup": "pageup",
                "pagedown": "pagedown", "home": "home", "end": "end", "space": "space"}
KEY_RE = re.compile(r"^(?:(?:ctrl|alt|shift)\+)*(?:[a-z0-9]|enter|esc|tab|up|down|left|right|backspace|delete|"
                    r"pageup|pagedown|home|end|space|f[0-9]{1,2})$")


@dataclass
class Peer:
    name: str
    url: str
    color: str = ""
    badge: str = ""
    groves: list[str] | None = None
    enabled: bool = True


def peers_path(g) -> Path:
    """Where the peers are listed: GROVE_PEERS, else peers.local.json beside repos.local.json."""
    named = os.environ.get("GROVE_PEERS", "").strip()
    return Path(named).expanduser() if named else Path(g.PACK_HOME) / PEERS_FILE


def bridge_url(text: str) -> str:
    """The WebSocket address a peer's url means: ws(s)://... as it is (with /ws
    when it has no path), https:// or http:// as wss:// or ws://, a bare
    host[:port] as wss://<it>/ws. "" when it is none of these."""
    text = text.strip()
    m = re.match(r"^(wss?|https?)://([^/\s?#]+)(/[^\s]*)?$", text)
    if m:
        scheme = {"https": "wss", "http": "ws"}.get(m.group(1), m.group(1))
        path = m.group(3) or ""
        return f"{scheme}://{m.group(2)}{path if path not in ('', '/') else '/ws'}"
    if re.match(r"^[A-Za-z0-9.-]+(:\d{1,5})?$", text):
        return f"wss://{text}/ws"
    return ""


def parse_peers(data) -> tuple[list[Peer], list[str]]:
    """The peers a peers file's JSON lists, and what is wrong with any it
    skips (each said once, as is). {"peers": [...]} or the list alone."""
    items = data.get("peers") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return [], ['it should be {"peers": [...]}']
    peers, errors, names = [], [], set()
    for i, item in enumerate(items):
        where = f"peer {i + 1}"
        if not isinstance(item, dict):
            errors.append(f"{where}: not an object")
            continue
        name = item.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name.strip()):
            errors.append(f"{where}: a name of 1 to 24 characters is needed")
            continue
        name = name.strip()
        where = f"peer {name}"
        if name.lower() in names:
            errors.append(f"{where}: listed twice (names are unique)")
            continue
        url = bridge_url(item["url"]) if isinstance(item.get("url"), str) else ""
        if not url:
            errors.append(f"{where}: its url should be wss://<host>/ws (or https://<host>, or <host>[:port])")
            continue
        color = item.get("color", "")
        if color and not (isinstance(color, str) and COLOR_RE.match(color)):
            errors.append(f"{where}: color should be #rrggbb; one is picked")
            color = ""
        badge = item.get("badge", "")
        badge = badge.strip()[:12] if isinstance(badge, str) else ""
        groves = item.get("groves")
        if groves is not None and not (isinstance(groves, list) and all(isinstance(x, str) and GROVE_ID_RE.match(x) for x in groves)):
            errors.append(f"{where}: groves should be a list of grove ids; all of its groves are shown")
            groves = None
        enabled = item.get("enabled", True)
        names.add(name.lower())
        peers.append(Peer(name=name, url=url, color=color or PALETTE[len(peers) % len(PALETTE)], badge=badge or name,
                          groves=groves, enabled=enabled is not False))
    return peers, errors


def load_peers(path: Path) -> tuple[list[Peer], list[str]]:
    """The peers listed at path: none, quietly, without the file."""
    if not path.is_file():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [], [f"{path} could not be read: {e}"]
    peers, errors = parse_peers(data)
    return peers, [f"{path.name}: {e}" for e in errors]


def bridge_key(key: str, char: str | None = None) -> tuple[str, str] | None:
    """A key pressed in grove tui as the bridge takes it: ("keys", name) or
    ("text", char) for a printable character that has no key name; None for
    one the bridge has no way to press."""
    name = TEXTUAL_KEYS.get(key, key)
    if len(name) == 1 and name.isupper():
        name = f"shift+{name.lower()}"
    if KEY_RE.match(name):
        return "keys", name
    if char and len(char) == 1 and char.isprintable():
        return "text", char
    return None


class Refused(Exception):
    """The bridge would not do it, or did not answer: the message says why."""


@dataclass
class PeerState:
    status: str = "connecting"    # connecting, online, offline, refused, too old
    error: str = ""
    since: float = field(default_factory=time.time)   # when the status last changed
    heard: float | None = None    # when the bridge last sent anything
    bridge: dict = field(default_factory=dict)        # its `bridge` object
    panes: list[dict] = field(default_factory=list)   # its session's panes
    herdr: dict = field(default_factory=dict)         # connected, error, version of its own herdr
    groves: list[dict] = field(default_factory=list)  # GroveInfo of the groves shown
    rows: list[dict] = field(default_factory=list)    # GroveRow of the groves shown
    board_read: bool = False      # a grove message with a board came
    boards: int = 0               # how many came
    remote: bool = False          # the board's PRs and tickets have been read there
    notes: list[str] = field(default_factory=list)
    board_error: str = ""
    load: dict = field(default_factory=dict)          # the machine's load (grove load --json), from the board


class PeerLink:
    """One machine's bridge, kept connected for as long as run() runs.
    on_change() is called (in the loop that runs it) when what the board shows
    of it changed: its status, its groves, its rows or its panes."""

    def __init__(self, peer: Peer, on_change=None, connect=None):
        self.peer = peer
        self.state = PeerState()
        self.on_change = on_change or (lambda: None)
        self._connect = connect
        self.ws = None
        self.waiting: dict[str, asyncio.Future] = {}
        self.expecting: dict[str, list[asyncio.Future]] = {}  # reads answered by a message of their own (repos.list: repos)
        self.tasks: dict[str, asyncio.Queue] = {}  # runs under way (task.run): what the bridge says of each, by id
        self.next_id = 0
        self.pane_sink = None        # the open pane view's: called with each frame / closed message
        self.watching: tuple | None = None  # (pane, cols, rows): asked again after a reconnect
        self.stopped = False

    # --- the connection ---------------------------------------------------------

    def connector(self):
        if self._connect:
            return self._connect
        import websockets  # only when a peer is linked: every other grove command runs without it
        return lambda url: websockets.connect(url, open_timeout=OPEN_TIMEOUT, ping_interval=20, ping_timeout=20,
                                              max_size=16 * 1024 * 1024, close_timeout=2)

    def set_status(self, status: str, error: str = "") -> None:
        if (status, error) != (self.state.status, self.state.error):
            self.state.status, self.state.error, self.state.since = status, error, time.time()
            self.on_change()

    async def run(self) -> None:
        wait = BACKOFF_FIRST
        while not self.stopped:
            try:
                async with self.connector()(self.peer.url) as ws:
                    self.ws = ws
                    wait = BACKOFF_FIRST
                    await self.serve(ws)
                if not self.stopped:
                    self.set_status("offline", "the bridge closed the connection")
            except asyncio.CancelledError:
                raise
            except TooOld as e:
                self.set_status("too old", str(e))
                wait = TOO_OLD_WAIT
            except Exception as e:  # noqa: BLE001 - any failure to reach it: offline, said, and tried again
                status, why = refusal(e)
                self.set_status(status, why)
                if status == "refused":
                    wait = REFUSED_WAIT
            finally:
                self.ws = None
                self.drop_waiting("the connection to " + self.peer.name + " dropped")
                if self.state.rows or self.state.panes:
                    # Gone until it is back: an offline machine's rows and panes are not shown as if live.
                    self.state.rows, self.state.panes = [], []
                    self.on_change()
            if self.stopped:
                return
            await asyncio.sleep(wait)
            wait = min(wait * 2, BACKOFF_MAX) if wait < REFUSED_WAIT else wait

    def stop(self) -> None:
        self.stopped = True
        ws = self.ws
        if ws is not None:
            asyncio.ensure_future(ws.close())

    async def serve(self, ws) -> None:
        first = json.loads(await asyncio.wait_for(ws.recv(), OPEN_TIMEOUT))
        if first.get("t") != "bridge" or not isinstance(first.get("bridge"), dict):
            raise TooOld("its bridge is older than protocol 1: update grove-bridge there")
        if not isinstance(first["bridge"].get("protocol"), int) or first["bridge"]["protocol"] < PROTOCOL:
            raise TooOld(f"its bridge speaks protocol {first['bridge'].get('protocol')!r}, not {PROTOCOL}")
        self.take(first)
        self.set_status("online")
        await ws.send(json.dumps({"t": "grove.watch"}))
        if self.watching:
            pane, cols, rows = self.watching
            await ws.send(json.dumps({"t": "watch", "pane": pane, "cols": cols, "rows": rows}))
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict):
                self.take(msg)

    def take(self, msg: dict) -> None:
        """One message from the bridge. Unknown types and fields are ignored (protocol: Versioning)."""
        s, t = self.state, msg.get("t")
        s.heard = time.time()
        if t == "bridge":
            s.bridge = msg["bridge"]
            s.herdr = s.bridge.get("herdr") or {}
            self.on_change()
        elif t == "session":
            view = msg.get("view") or {}
            s.panes = [p for p in view.get("panes") or [] if isinstance(p, dict) and self.shows(p.get("grove"))]
            s.herdr = {"connected": bool(view.get("connected")), "error": view.get("error", ""), "version": view.get("version", "")}
            self.on_change()
        elif t == "grove":
            s.groves = [x for x in msg.get("groves") or [] if isinstance(x, dict) and self.shows(x.get("id"))]
            board = msg.get("board")
            s.board_error = msg.get("error", "") or ""
            if isinstance(board, dict):
                s.board_read = True
                s.boards += 1
                s.remote = bool(board.get("remote"))
                s.notes = [n for n in board.get("notes") or [] if isinstance(n, str)]
                s.load = board["load"] if isinstance(board.get("load"), dict) else {}
                s.rows = [r for r in board.get("rows") or [] if isinstance(r, dict) and self.shows(r.get("grove"))]
            else:
                s.rows = []
            self.on_change()
        elif t in ("frame", "closed"):
            if self.pane_sink:
                self.pane_sink(msg)
        elif t in self.expecting:
            for fut in self.expecting.pop(t):
                if not fut.done():
                    fut.set_result(msg)
        elif t in ("task.out", "task.file", "task.end", "error") and str(msg.get("id")) in self.tasks:
            if t == "error":  # a bridge without tasks says "unknown message task.run"
                msg = {"t": "task.end", "id": msg.get("id"), "ok": False, "message": str(msg.get("message", "refused"))}
            self.tasks[str(msg.get("id"))].put_nowait(msg)
        elif t in ("grove.result", "pins.result", "ok", "error"):
            fut = self.waiting.pop(str(msg.get("id")), None) if msg.get("id") is not None else None
            if fut and not fut.done():
                fut.set_result(msg)

    def shows(self, grove) -> bool:
        """A grove (or a pane of one) the peer's "groves" lets on the board; a pane of no grove passes."""
        return self.peer.groves is None or not grove or grove in self.peer.groves

    def drop_waiting(self, why: str) -> None:
        for fut in [*self.waiting.values(), *(f for fs in self.expecting.values() for f in fs)]:
            if not fut.done():
                fut.set_exception(Refused(why))
        self.waiting.clear()
        self.expecting.clear()
        for q in self.tasks.values():
            q.put_nowait({"t": "task.lost", "message": why})

    # --- asking -----------------------------------------------------------------

    async def send(self, msg: dict) -> None:
        if self.ws is None or self.state.status != "online":
            raise Refused(f"{self.peer.name} is {self.state.status}" + (f" ({self.state.error})" if self.state.error else ""))
        await self.ws.send(json.dumps(msg))

    async def request(self, msg: dict, timeout: float) -> dict:
        """msg with an id of its own, and the answer that echoes it."""
        self.next_id += 1
        rid = f"tui-{self.next_id}"
        fut = asyncio.get_running_loop().create_future()
        self.waiting[rid] = fut
        try:
            await self.send({**msg, "id": rid})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise Refused(f"{self.peer.name} did not answer in {int(timeout)}s") from None
        finally:
            self.waiting.pop(rid, None)

    async def read(self, msg: dict, answer: str, timeout: float = 30.0) -> dict:
        """A read the bridge answers with a message of its own type (repos.list: repos), not an id."""
        fut = asyncio.get_running_loop().create_future()
        self.expecting.setdefault(answer, []).append(fut)
        try:
            await self.send(msg)
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise Refused(f"{self.peer.name} did not answer in {int(timeout)}s") from None

    async def grove_do(self, action: str, grove: str, **fields) -> tuple[bool, str]:
        """grove.do on that machine: (ok, what grove printed or the bridge's refusal)."""
        answer = await self.request({"t": "grove.do", "action": action, "grove": grove, **fields}, ACTION_TIMEOUT)
        if answer.get("t") == "error":
            return False, str(answer.get("message", ""))
        return bool(answer.get("ok")), str(answer.get("out", ""))

    async def task(self, fields: dict, out, dest: Path) -> "TaskResult":
        """task.run on that machine: its output to out(text) as it comes, the files it
        sends back kept beside their final place until the task ends well, then moved
        into dest. Raises Refused when the connection is lost (the run stops there)."""
        self.next_id += 1
        rid = f"task-{self.next_id}"
        queue: asyncio.Queue = asyncio.Queue()
        self.tasks[rid] = queue
        parts: dict[str, Path] = {}
        scratch = dest / f".grove-part-{uuid.uuid4().hex[:12]}"  # this run's own: another run's files are never touched
        try:
            await self.send({"t": "task.run", "id": rid, **fields})
            while True:
                msg = await queue.get()
                t = msg.get("t")
                if t == "task.out":
                    out(str(msg.get("text", "")))
                elif t == "task.file":
                    rel = str(msg.get("path", ""))
                    if not safe_rel(rel):
                        raise Refused(f"{self.peer.name} sent a file called {rel!r}: refused, nothing kept")
                    part = scratch / rel
                    part.parent.mkdir(parents=True, exist_ok=True)
                    first = rel not in parts or msg.get("offset") == 0
                    try:
                        chunk = base64.b64decode(str(msg.get("data", "")), validate=True)
                    except ValueError:
                        raise Refused(f"{self.peer.name} sent {rel} in a form that is not base64") from None
                    with open(part, "wb" if first else "ab") as f:
                        f.write(chunk)
                    parts[rel] = part
                elif t == "task.lost":
                    raise Refused(f"{msg.get('message')}: the task there was stopped, and nothing was copied back")
                elif t == "task.end":
                    ok = bool(msg.get("ok"))
                    done = []
                    if ok:
                        for rel, part in parts.items():
                            final = dest / rel
                            final.parent.mkdir(parents=True, exist_ok=True)
                            part.replace(final)
                            done.append(rel)
                        parts = {}
                    return TaskResult(ok=ok, code=msg.get("code") if isinstance(msg.get("code"), int) else None,
                                      message=str(msg.get("message", "")), files=done,
                                      missing=[x for x in msg.get("missing") or [] if isinstance(x, str)])
        finally:
            self.tasks.pop(rid, None)
            shutil.rmtree(scratch, ignore_errors=True)  # a run that did not end well leaves no half file

    async def type_text(self, pane: str, text: str, submit: bool = False, clear: bool = False) -> None:
        msg = {"t": "send", "pane": pane, "text": text}
        if submit:
            msg["submit"] = True
        if clear:
            msg["clear"] = True
        await self.answered(await self.request(msg, TYPE_TIMEOUT))

    async def press(self, pane: str, keys: list[str]) -> None:
        await self.answered(await self.request({"t": "keys", "pane": pane, "keys": keys}, TYPE_TIMEOUT))

    @staticmethod
    async def answered(answer: dict) -> None:
        if answer.get("t") == "error":
            raise Refused(str(answer.get("message", "refused")))

    async def watch(self, pane: str, cols: int, rows: int, sink) -> None:
        self.pane_sink, self.watching = sink, (pane, cols, rows)
        await self.send({"t": "watch", "pane": pane, "cols": cols, "rows": rows})

    async def unwatch(self) -> None:
        self.pane_sink, self.watching = None, None
        try:
            await self.send({"t": "unwatch"})
        except Exception:  # noqa: BLE001 - gone already: there is nothing to stop
            pass

    # --- what it holds ------------------------------------------------------------

    def grove_info(self, grove: str) -> dict:
        return next((x for x in self.state.groves if x.get("id") == grove), {})

    def panes_of(self, workspace: str | None) -> list[dict]:
        """The panes of a row's workspace, agents first, the most needs-you first."""
        if not workspace:
            return []
        rank = ("blocked", "done", "working", "idle", "unknown")
        found = [p for p in self.state.panes if p.get("workspace_id") == workspace]
        return sorted(found, key=lambda p: (not p.get("agent"), rank.index(p["status"]) if p.get("status") in rank else len(rank)))

    def agent_pane(self, workspace: str | None) -> dict | None:
        return next((p for p in self.panes_of(workspace) if p.get("agent")), None)


@dataclass
class TaskResult:
    ok: bool
    code: int | None = None
    message: str = ""
    files: list[str] = field(default_factory=list)    # outputs copied back, as asked
    missing: list[str] = field(default_factory=list)  # outputs the task did not make


def safe_rel(path: str) -> bool:
    """A file path inside a checkout: relative, with no .., drive or backslash."""
    return bool(path) and not path.startswith("/") and not re.search(r'[\\:\0]', path) and ".." not in path.split("/")


class TooOld(Exception):
    pass


def refusal(e: Exception) -> tuple[str, str]:
    """(status, why) for a connection that failed: refused for a 401 / 403 upgrade, else offline."""
    response = getattr(e, "response", None)
    code = getattr(response, "status_code", None) or getattr(e, "status_code", None)
    if code in (401, 403):
        body = getattr(response, "body", b"") or b""
        text = body.decode("utf-8", "replace").strip() if isinstance(body, (bytes, bytearray)) else str(body)
        hint = "not through tailscale serve, or this login is not allowed there" if code == 401 else "this login or origin is not allowed there"
        return "refused", f"{code} {text or hint}"
    why = str(e) or type(e).__name__
    if isinstance(e, asyncio.TimeoutError):
        why = "no answer"
    elif isinstance(e, OSError) and e.strerror:
        why = e.strerror
    return "offline", why[:160]


# --- a remote row as grove tui's board rows are -----------------------------------

def review_line(pr: dict) -> str:
    """A review checkout's PR state as grove's status line: "PR open, approved"."""
    state = {"OPEN": "draft" if pr.get("draft") else "open", "MERGED": "merged", "CLOSED": "closed"}.get(pr.get("state", ""), "open")
    decision = {"APPROVED": ", approved", "CHANGES_REQUESTED": ", changes requested"}.get(pr.get("decision", ""), "")
    return f"PR {state}{decision}"


def peer_row(link: PeerLink, r: dict) -> dict:
    """A bridge's GroveRow in the shape of grove tui's own rows (Board.rows),
    for the cells and filters they share, marked with its machine ("peer")
    and keeping the bridge's own row as "remote"."""
    kind = str(r.get("kind", "")) or "other"
    slim = r.get("pr") if isinstance(r.get("pr"), dict) else None
    pr = None
    if slim:
        if kind == "review":
            pr = {"number": slim.get("number"), "review": review_line(slim)}
        else:
            checks = slim.get("checks") or {}
            pr = {"number": slim.get("number"), "state": slim.get("state", "") or "OPEN", "isDraft": bool(slim.get("draft")),
                  "reviewDecision": slim.get("decision", ""), "url": slim.get("url", ""), "title": slim.get("title", ""),
                  "baseRefName": r.get("base", ""),
                  "_checks": (int(checks.get("passed") or 0), int(checks.get("failed") or 0), int(checks.get("pending") or 0))}
    pane = link.agent_pane(r.get("workspace"))
    where = f"{pane['workspace']} · {pane['tab']}" if pane and pane.get("workspace") else "-"
    agent, agent_top = str(r.get("agent") or "-"), str(r.get("agentTop") or "-")
    if pane and pane.get("status") in ("blocked", "done", "working", "idle") and pane["status"] != agent_top:
        agent = agent_top = pane["status"]  # the session, every few seconds, is fresher than the board's read
    ticket_url = str(r.get("ticketUrl", ""))
    grove = str(r.get("grove", ""))
    return {
        "id": f"peer\0{link.peer.name}\0{r.get('id', '')}", "peer": link.peer.name, "grove": grove,
        "grove_name": link.grove_info(grove).get("name", grove), "remote": r,
        "repo": str(r.get("repo", "")), "folder": str(r.get("folder", "")), "path": str(r.get("path", "")), "elsewhere": False,
        "branch": str(r.get("branch", "")), "kind": kind, "where": where, "workspace": r.get("workspace"),
        "agent": agent, "agent_top": agent_top, "agents": [],
        "ticket": str(r.get("ticket", "")), "tracker": "github" if ticket_url else ("jira" if r.get("ticket") else ""),
        "tracker_repo": "", "ticket_url": ticket_url, "status": str(r.get("ticketStatus", "")),
        "ticket_summary": str(r.get("summary", "")) if kind != "review" else "", "summary": str(r.get("summary", "")),
        "pr": pr, "git": {"ahead": r.get("ahead"), "behind": r.get("behind"), "dirty": r.get("dirty") or 0, "base": r.get("base", "")},
        "base": str(r.get("base", "")), "epic": str(r.get("epic", "")), "epic_branch": bool(r.get("epicBranch")),
        "pending": bool(r.get("removing")), "pending_why": "", "herdr_read": True, "models": [], "model": str(r.get("model", "")),
        "mine": None, "running": [], "urls": [u for u in r.get("urls") or [] if isinstance(u, str)],
        "is_running": bool(r.get("running")), "needs": bool(r.get("needsYou")), "state": str(r.get("state", "")),
        "name": str(r.get("name") or ""), "pinned": bool(r.get("pinned")),
        "use": r["use"] if isinstance(r.get("use"), (int, float)) else 0.0,
    }


# --- starting work on the machine with room ----------------------------------------

READ_TIMEOUT = 10.0  # seconds for each machine to answer with its board


def has_room(load: dict) -> bool:
    """Whether a machine's reported load says one more agent may start: its own
    verdict ("room"), else true when it reports none (a grove from before load)."""
    return bool(load.get("room", True)) if load else True


def free_memory(load: dict) -> int:
    return int(load.get("freeMemoryMB") or 0) if load else 0


async def read_board(link: PeerLink, timeout: float = READ_TIMEOUT) -> None:
    """Wait until the link has its machine's board (or says it cannot)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if link.state.board_read or link.state.status in ("refused", "too old"):
            return
        await asyncio.sleep(0.05)


async def start_where(peers: list[Peer], action: str, fields: dict, require_room: bool = True,
                      connect=None) -> tuple[str | None, str]:
    """Start new-quick / new-ticket (grove.do) on the first of peers that is
    online and has room, the one with most memory available first (require_room
    False: the first online, whatever it has: it queues the start itself).
    (name, what grove there printed), or (None, why none could)."""
    links = [PeerLink(p, connect=connect) for p in peers]
    tasks = [asyncio.ensure_future(link.run()) for link in links]
    try:
        await asyncio.gather(*(read_board(link) for link in links))
        online = [link for link in links if link.state.status == "online" and link.state.board_read]
        full = [link.peer.name for link in online if not has_room(link.state.load)]
        usable = [link for link in online if not require_room or has_room(link.state.load)]
        usable.sort(key=lambda link: -free_memory(link.state.load))
        if not usable:
            away = [f"{link.peer.name} {link.state.status}" + (f" ({link.state.error})" if link.state.error else "")
                    for link in links if link not in online]
            why = ", ".join([*(f"{n} is full" for n in full), *away])
            return None, why or "no linked machine"
        link = usable[0]
        groves = [x for x in link.state.groves if not x.get("unsupported") and not x.get("error")]
        if not groves:
            return None, f"{link.peer.name} has no grove that answers"
        ok, out = await link.grove_do(action, groves[0]["id"], **fields)
        if not ok:
            return None, f"{link.peer.name}: {out or 'it refused'}"
        return link.peer.name, out
    except Refused as e:
        return None, str(e)
    finally:
        for link in links:
            link.stop()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run_task(peer: Peer, fields: dict, out, dest: Path, connect=None) -> TaskResult:
    """fields as a task.run (repo, commit, name, args, outputs, branch) on that machine, its first
    grove that answers. Raises Refused: not reachable, no grove there, the connection lost."""
    link = PeerLink(peer, connect=connect)
    run = asyncio.ensure_future(link.run())
    try:
        await read_board(link)
        if link.state.status != "online":
            raise Refused(f"{peer.name} is {link.state.status}" + (f" ({link.state.error})" if link.state.error else ""))
        groves = [x for x in link.state.groves if not x.get("unsupported") and not x.get("error")]
        if not groves:
            raise Refused(f"{peer.name} has no grove that answers")
        chosen = groves[0]
        if len(groves) > 1:  # a bridge with several (Windows and WSL): the first that lists the repo
            try:
                listed = (await link.read({"t": "repos.list"}, "repos")).get("repos") or []
            except Refused:
                listed = []
            have = {x.get("grove") for x in listed if isinstance(x, dict) and x.get("name") == fields.get("repo")}
            chosen = next((g for g in groves if g["id"] in have), None)
            if chosen is None:
                raise Refused(f"none of {peer.name}'s groves lists the repo {fields.get('repo')}: add it there first (grove add-repo)")
        result = await link.task({**fields, "grove": chosen["id"]}, out, dest)
        if not result.ok and result.message.startswith("unknown message"):
            raise Refused(f"{peer.name}'s bridge is too old to run tasks for another machine: update grove-bridge there")
        return result
    finally:
        link.stop()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)


# --- grove machine add / list / remove ----------------------------------------------
# Linking a machine without writing peers.local.json by hand: the address as it is
# pasted, tried against the bridge first, then added to the file as one more entry.

DEFAULT_PORT = 7341  # grove bridge's own port, tried when the address has none and 443 does not answer


def address_candidates(text: str) -> list[str]:
    """The bridge urls an address may mean, in the order to try: as written, then
    the same host on the bridge's own port when the address names none."""
    url = bridge_url(text)
    if not url:
        raise Refused(f'"{text.strip()}" is not an address: paste the machine\'s tailnet name, '
                      "e.g. lab.<tailnet>.ts.net or lab.<tailnet>.ts.net:7341")
    m = re.match(r"^(wss?)://([^/]+)(/.*)$", url)
    scheme, host, path = m.groups()
    return [url] if ":" in host else [url, f"{scheme}://{host}:{DEFAULT_PORT}{path}"]


def default_connect():
    import websockets  # only here: every other grove command runs without it
    return lambda url: websockets.connect(url, open_timeout=OPEN_TIMEOUT, close_timeout=2)


async def read_bridge(url: str, connect=None) -> dict:
    """The `bridge` info the bridge at url sends first. Raises Refused (with what
    is wrong, said plainly) when it does not answer, will not let this login in,
    or is older than protocol 1."""
    connect = connect or default_connect()
    try:
        async with connect(url) as ws:
            first = json.loads(await asyncio.wait_for(ws.recv(), OPEN_TIMEOUT))
    except Exception as e:  # noqa: BLE001 - every failure to reach it is said, not raised
        status, why = refusal(e)
        if status == "refused":
            raise Refused(f"{url} does not let this login in ({why}). Its bridge allows only the logins in its `allow` "
                          "setting, and only through tailscale serve: run `grove bridge setup --allow <login>` there.") from None
        raise Refused(f"nothing answers at {url} ({why}).") from None
    info = first.get("bridge") if isinstance(first, dict) and first.get("t") == "bridge" else None
    if not isinstance(info, dict):
        raise Refused(f"{url} answers, but is not a grove bridge of protocol {PROTOCOL} (an older one: update grove-bridge there).")
    if not isinstance(info.get("protocol"), int) or info["protocol"] < PROTOCOL:
        raise Refused(f"the bridge at {url} speaks protocol {info.get('protocol')!r}, too old for {PROTOCOL}: update grove-bridge there.")
    return info


async def probe(address: str, connect=None) -> tuple[str, dict]:
    """(url, bridge info) of the bridge an address means: as written, else on port 7341."""
    problems = []
    for url in address_candidates(address):
        try:
            return url, await read_bridge(url, connect)
        except Refused as e:
            # A bridge that answered and said no is the answer; only silence tries the next port.
            if not str(e).startswith("nothing answers"):
                raise
            problems.append(str(e))
    raise Refused(" ".join(problems) + " Is `grove bridge` running there, and is this machine on the same tailnet?")


def machine_name(address: str, info: dict, name: str | None = None) -> str:
    """--name, else the bridge's own name, else the host's first label."""
    chosen = (name or info.get("name") or "").strip()
    if not chosen:
        host = re.sub(r"^\w+://", "", address.strip()).split("/")[0].split(":")[0]
        chosen = host.split(".")[0]
    if not NAME_RE.match(chosen):
        raise Refused(f'"{chosen}" is not a name: 1 to 24 characters (--name gives one).')
    return chosen


def read_entries(path: Path) -> tuple[object, list]:
    """The file's JSON as it is, and its list of entries ([] without the file)."""
    if not path.is_file():
        data = {"peers": []}
        return data, data["peers"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused(f"{path} could not be read: {e}") from None
    items = data.get("peers") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise Refused(f'{path}: it should be {{"peers": [...]}}; fix it first, nothing was changed.')
    return data, items


def write_entries(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def add_machine(path: Path, address: str, info: dict, url: str, name: str | None = None) -> Peer:
    """Add the machine to the peers file: one entry at the end, the others as they were.
    Refuses a name or a url that is listed already."""
    data, items = read_entries(path)
    chosen = machine_name(address, info, name)
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("name", "")).strip().lower() == chosen.lower():
            raise Refused(f'A machine called "{chosen}" is linked already ({path.name}); give this one another name with --name.')
        if isinstance(item.get("url"), str) and bridge_url(item["url"]) == url:
            raise Refused(f'{url} is linked already, as "{item.get("name", "?")}".')
    used = {i.get("color") for i in items if isinstance(i, dict)}
    color = next((c for c in PALETTE if c not in used), PALETTE[len(items) % len(PALETTE)])
    entry = {"name": chosen, "url": url, "color": color, "badge": chosen[:12]}
    items.append(entry)
    write_entries(path, data)
    return Peer(name=chosen, url=url, color=color, badge=entry["badge"])


def remove_machine(path: Path, name: str) -> str:
    """Take the machine called name out of the file, the others as they were; its name as listed."""
    data, items = read_entries(path)
    for i, item in enumerate(items):
        if isinstance(item, dict) and str(item.get("name", "")).strip().lower() == name.strip().lower():
            del items[i]
            write_entries(path, data)
            return str(item["name"])
    listed = ", ".join(str(i.get("name")) for i in items if isinstance(i, dict)) or "none"
    raise Refused(f'No linked machine is called "{name}" (linked: {listed}).')


async def reachable(peers: list[Peer], connect=None) -> dict[str, str]:
    """Each peer's name -> "" when its bridge answers now, else why not."""
    async def one(p: Peer) -> tuple[str, str]:
        try:
            await read_bridge(p.url, connect)
            return p.name, ""
        except Refused as e:
            return p.name, str(e)
    return dict(await asyncio.gather(*(one(p) for p in peers)))
