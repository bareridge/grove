"""Linked machines (grove_peers): peers.local.json read and checked, a link
to a machine's grove bridge (bridge protocol 1) kept and asked, and grove
tui showing and acting on another machine's rows through it.

The bridge is FakeBridge: a real WebSocket server on 127.0.0.1 (websockets),
in the test's own event loop, that speaks the protocol's messages from data
and records what it is sent. Nothing reaches another machine.
"""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import threading
import threading

import pytest
import websockets

from conftest import CHECKOUT, until
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import Ran, confirm, pick

sys.path.insert(0, str(CHECKOUT))
import grove_peers as gp  # noqa: E402
import grove_tui  # noqa: E402


# --- peers.local.json ---------------------------------------------------------------

def test_bridge_url_takes_what_a_person_would_write():
    assert gp.bridge_url("wss://lab.example.ts.net/ws") == "wss://lab.example.ts.net/ws"
    assert gp.bridge_url("https://lab.example.ts.net") == "wss://lab.example.ts.net/ws"
    assert gp.bridge_url("https://lab.example.ts.net:7341/") == "wss://lab.example.ts.net:7341/ws"
    assert gp.bridge_url("lab.example.ts.net:7341") == "wss://lab.example.ts.net:7341/ws"
    assert gp.bridge_url("ws://127.0.0.1:7341") == "ws://127.0.0.1:7341/ws"
    assert gp.bridge_url("http://127.0.0.1:7341/ws") == "ws://127.0.0.1:7341/ws"
    assert gp.bridge_url("ftp://lab") == "" and gp.bridge_url("not a url") == ""


def test_peers_are_checked_and_what_is_wrong_is_said():
    peers, errors = gp.parse_peers({"peers": [
        {"name": "Lab", "url": "lab.example.ts.net"},
        {"name": "Desk", "url": "wss://desk.example.ts.net/ws", "color": "#123456", "badge": "D", "groves": ["wsl"], "enabled": False},
        {"name": "lab", "url": "wss://x/ws"},                # a name twice
        {"name": "", "url": "wss://x/ws"},                   # no name
        {"name": "Bad", "url": "ftp://x"},                   # no bridge url
        {"name": "Odd", "url": "wss://odd/ws", "color": "red", "groves": "wsl"},  # kept, with its defaults
        "nope",
    ]})
    assert [p.name for p in peers] == ["Lab", "Desk", "Odd"]
    lab, desk, odd = peers
    assert (lab.url, lab.badge, lab.enabled, lab.groves) == ("wss://lab.example.ts.net/ws", "Lab", True, None)
    assert lab.color.startswith("#")
    assert (desk.color, desk.badge, desk.groves, desk.enabled) == ("#123456", "D", ["wsl"], False)
    assert odd.groves is None and odd.color in gp.PALETTE
    assert len(errors) == 6, errors
    assert any("listed twice" in e for e in errors) and any("color" in e for e in errors)
    assert gp.parse_peers([{"name": "A", "url": "a"}])[0][0].name == "A"  # the list alone
    assert gp.parse_peers({"nope": 1}) == ([], ['it should be {"peers": [...]}'])


def test_no_peers_file_is_no_peers_and_a_broken_one_says_so(tmp_path):
    assert gp.load_peers(tmp_path / "peers.local.json") == ([], [])
    (tmp_path / "peers.local.json").write_text("{not json")
    peers, errors = gp.load_peers(tmp_path / "peers.local.json")
    assert peers == [] and "could not be read" in errors[0]


def test_peers_path_is_beside_repos_local_or_grove_peers(tmp_path, monkeypatch):
    class G:
        PACK_HOME = tmp_path
    monkeypatch.delenv("GROVE_PEERS", raising=False)
    assert gp.peers_path(G) == tmp_path / "peers.local.json"
    monkeypatch.setenv("GROVE_PEERS", str(tmp_path / "other.json"))
    assert gp.peers_path(G) == tmp_path / "other.json"


def test_keys_as_the_bridge_presses_them():
    assert gp.bridge_key("escape") == ("keys", "esc")
    assert gp.bridge_key("enter") == ("keys", "enter")
    assert gp.bridge_key("shift+tab") == ("keys", "shift+tab")
    assert gp.bridge_key("ctrl+c") == ("keys", "ctrl+c")
    assert gp.bridge_key("a", "a") == ("keys", "a")
    assert gp.bridge_key("A", "A") == ("keys", "shift+a")
    assert gp.bridge_key("1", "1") == ("keys", "1")
    assert gp.bridge_key("question_mark", "?") == ("text", "?")
    assert gp.bridge_key("f12") == ("keys", "f12")
    assert gp.bridge_key("ctrl+question_mark") is None


# --- a fake bridge ---------------------------------------------------------------------

def bridge_row(**kw) -> dict:
    """A GroveRow as the bridge sends it (bridge-protocol.md: The Grove board)."""
    row = {"id": "local\0app\0/home/me/dev/app/GH-12-Widget", "grove": "local", "repo": "app", "folder": "GH-12-Widget",
           "path": "/home/me/dev/app/GH-12-Widget", "branch": "GH-12-Widget", "kind": "ticket", "state": "in review",
           "agent": "idle", "agentTop": "idle", "workspace": "w1", "ticket": "GH-12", "ticketStatus": "open",
           "ticketUrl": "https://example.invalid/issues/12", "summary": "Draw the widget",
           "pr": {"number": 40, "state": "OPEN", "draft": False, "decision": "APPROVED", "url": "https://example.invalid/pull/40",
                  "title": "GH-12: Draw the widget", "checks": {"passed": 3, "failed": 0, "pending": 0}},
           "ahead": 2, "behind": 0, "dirty": 0, "base": "main", "epic": "", "epicBranch": False, "needsYou": False,
           "removing": False, "model": "opus-5.5", "urls": [], "running": False, "nudge": None}
    row.update(kw)
    return row


SCREEN = b"\x1b[2J\x1b[1;1H\x1b[1;32mhello from the lab\x1b[0m\x1b[2;1H> waiting"


class FakeBridge:
    """A grove bridge on 127.0.0.1, from data: bridge first, then session; grove
    on grove.watch; frame on watch; ok / grove.result for requests, recorded."""

    def __init__(self, rows=None, panes=None, protocol=1, results=None, load=None, task=None):
        self.task = task  # task.run: a function of the message, returning what to answer (a dict each, or "close"); None: unknown, as a bridge before tasks
        self.load = load  # the machine's load, in its board (grove load --json)
        self.rows = rows if rows is not None else [bridge_row()]
        self.panes = panes if panes is not None else [
            {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "workspace": "GH-12-Widget (app)", "tab": "1",
             "name": "Claude", "agent": "Claude", "agent_id": "claude", "status": "idle", "chat": True, "grove": "local"}]
        self.protocol, self.results = protocol, results or {}
        self.got: list[dict] = []
        self.conns = set()
        self.server = None

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/ws"

    async def start(self, port: int = 0):
        self.server = await websockets.serve(self.handle, "127.0.0.1", port)
        return self

    async def stop(self):
        self.server.close()
        for ws in list(self.conns):
            await ws.close()
        await self.server.wait_closed()

    def groves(self) -> list[dict]:
        return [{"id": "local", "name": "Lab box", "color": "", "herdr": True, "herdrError": "", "error": "", "read": True,
                 "unsupported": False, "features": {}, "version": "1.0.0", "contracts": {"board": 1}}]

    def repos_listed(self) -> list[dict]:
        return [{"grove": "local", "name": "app", "tracker": "github:me/app", "defaultChange": "ticket"}]

    async def handle(self, ws):
        self.conns.add(ws)
        try:
            if self.protocol:
                await ws.send(json.dumps({"t": "bridge", "bridge": {"protocol": self.protocol, "name": "Lab", "machine": "LAB",
                                                                    "version": "abc", "herdr": {"connected": True}, "groves": self.groves()}}))
            await ws.send(json.dumps({"t": "session", "version": "abc", "view": {"connected": True, "panes": self.panes}}))
            async for raw in ws:
                msg = json.loads(raw)
                self.got.append(msg)
                t = msg.get("t")
                if t == "grove.watch":
                    await self.push_board(ws)
                elif t == "watch":
                    await ws.send(json.dumps({"t": "frame", "pane": msg["pane"], "full": True, "width": msg.get("cols", 80),
                                              "height": msg.get("rows", 24), "bytes": base64.b64encode(SCREEN).decode()}))
                elif t == "grove.do":
                    ok, out = self.results.get(msg["action"], (True, f"did {msg['action']}"))
                    await ws.send(json.dumps({"t": "grove.result", "id": msg["id"], "action": msg["action"], "grove": msg.get("grove"),
                                              "ok": ok, "out": out}))
                elif t in ("send", "keys"):
                    await ws.send(json.dumps({"t": "ok", "id": msg["id"]}))
                elif t == "task.run" and self.task:
                    for reply in self.task(msg):
                        if reply == "close":
                            await ws.close()
                            return
                        await ws.send(json.dumps({"id": msg["id"], **reply}))
                elif t == "repos.list":
                    await ws.send(json.dumps({"t": "repos", "repos": self.repos_listed(), "error": ""}))
                else:
                    await ws.send(json.dumps({"t": "error", "id": msg.get("id"), "message": f"unknown message {t}"}))
        except websockets.ConnectionClosed:
            pass
        finally:
            self.conns.discard(ws)

    async def push_board(self, ws=None):
        msg = json.dumps({"t": "grove", "groves": self.groves(),
                          "board": {"groveName": "Lab box", "at": 1, "remote": True, "herdr": True, "rows": self.rows,
                                    "reviews": [], "mine": [], "notes": [],
                                    **({"load": self.load} if self.load is not None else {})}})
        for c in ([ws] if ws else list(self.conns)):
            await c.send(msg)

    def sent(self, t: str) -> list[dict]:
        return [m for m in self.got if m.get("t") == t]


async def eventually(test, what: str, seconds: float = 10.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not test():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.02)


# --- the link ----------------------------------------------------------------------------

def test_a_link_reads_the_board_asks_and_comes_back_after_a_restart(monkeypatch):
    monkeypatch.setattr(gp, "BACKOFF_FIRST", 0.05)

    async def go():
        bridge = await FakeBridge().start()
        port = bridge.server.sockets[0].getsockname()[1]
        link = gp.PeerLink(gp.Peer(name="Lab", url=bridge.url, color="#a07ce0", badge="Lab"))
        task = asyncio.ensure_future(link.run())
        await eventually(lambda: link.state.rows, "the board")
        assert link.state.status == "online" and link.state.bridge["name"] == "Lab"
        assert bridge.sent("grove.watch")
        assert link.agent_pane("w1")["pane_id"] == "w1:p1"
        assert await link.grove_do("close", "local", repo="app", folder="GH-12-Widget") == (True, "did close")
        assert bridge.sent("grove.do")[0] == {"t": "grove.do", "action": "close", "grove": "local", "repo": "app",
                                              "folder": "GH-12-Widget", "id": "tui-1"}
        await link.type_text("w1:p1", "hello", submit=True)
        assert bridge.sent("send")[0]["text"] == "hello" and bridge.sent("send")[0]["submit"] is True
        repos = await link.read({"t": "repos.list"}, "repos")
        assert repos["repos"][0]["name"] == "app"

        # The machine goes away: offline, its rows gone; back, it reconnects and watches again.
        await bridge.stop()
        await eventually(lambda: link.state.status == "offline", "offline")
        assert link.state.rows == [] and link.state.panes == []
        with pytest.raises(gp.Refused, match="offline"):
            await link.grove_do("close", "local", repo="app", folder="GH-12-Widget")
        bridge2 = await FakeBridge().start(port)
        await eventually(lambda: link.state.status == "online" and link.state.rows, "back online")
        assert bridge2.sent("grove.watch")
        link.stop()
        task.cancel()
        await bridge2.stop()
    asyncio.run(go())


def test_a_bridge_older_than_protocol_1_is_too_old(monkeypatch):
    async def go():
        bridge = await FakeBridge(protocol=0).start()
        link = gp.PeerLink(gp.Peer(name="Old", url=bridge.url))
        task = asyncio.ensure_future(link.run())
        await eventually(lambda: link.state.status == "too old", "too old")
        assert "older than protocol 1" in link.state.error
        task.cancel()
        await bridge.stop()
    asyncio.run(go())


def test_an_unreachable_machine_is_offline_with_why():
    async def go():
        link = gp.PeerLink(gp.Peer(name="Gone", url="ws://127.0.0.1:9/ws"))
        task = asyncio.ensure_future(link.run())
        await eventually(lambda: link.state.status == "offline", "offline")
        assert link.state.error
        task.cancel()
    asyncio.run(go())


def test_only_the_groves_a_peer_names_are_shown():
    link = gp.PeerLink(gp.Peer(name="Win", url="ws://x/ws", groves=["wsl"]))
    link.take({"t": "grove", "groves": [{"id": "local"}, {"id": "wsl"}],
               "board": {"remote": True, "rows": [bridge_row(grove="local"), bridge_row(grove="wsl", id="wsl\0x")]}})
    assert [g["id"] for g in link.state.groves] == ["wsl"]
    assert [r["grove"] for r in link.state.rows] == ["wsl"]


def test_a_remote_row_in_the_boards_shape():
    link = gp.PeerLink(gp.Peer(name="Lab", url="ws://x/ws"))
    link.take({"t": "session", "view": {"connected": True, "panes": FakeBridge().panes}})
    link.take({"t": "grove", "groves": FakeBridge().groves(), "board": {"remote": True, "rows": []}})
    row = gp.peer_row(link, bridge_row())
    assert row["id"].startswith("peer\0Lab\0") and row["peer"] == "Lab" and row["grove_name"] == "Lab box"
    assert row["pr"]["_checks"] == (3, 0, 0) and row["pr"]["reviewDecision"] == "APPROVED"
    assert row["where"] == "GH-12-Widget (app) · 1" and row["agent_top"] == "idle"
    assert row["tracker"] == "github" and row["ticket_url"].endswith("/issues/12")
    review = gp.peer_row(link, bridge_row(kind="review", folder="review-PR7", workspace=None,
                                          pr={"number": 7, "state": "MERGED", "draft": False, "decision": "", "checks": {}}))
    assert review["pr"] == {"number": 7, "review": "PR merged"} and review["where"] == "-"
    # The session is fresher than the board: a pane now blocked shows blocked.
    link.state.panes[0]["status"] = "blocked"
    assert gp.peer_row(link, bridge_row())["agent_top"] == "blocked"
    assert grove_tui.needs_you(gp.peer_row(link, bridge_row()))


# --- grove tui with a linked machine -------------------------------------------------------

def drive_linked(sb, g, monkeypatch, steps, bridge_kw=None, size=(160, 50)):
    """grove tui over the fake board world, with one linked machine, Lab: the fake bridge."""
    ran = Ran(g)
    monkeypatch.setattr(grove_tui, "open_url", lambda url: ran.argv.append(["browse", url]) or True)

    async def go():
        bridge = await FakeBridge(**(bridge_kw or {})).start()
        peers = sb.root / "peers.json"
        peers.write_text(json.dumps({"peers": [{"name": "Lab", "url": bridge.url, "color": "#a07ce0"}]}))
        monkeypatch.setenv("GROVE_PEERS", str(peers))
        app = grove_tui.GroveTui(g)
        app.run_blocking = ran
        try:
            async with app.run_test(size=size) as pilot:
                await until(pilot, lambda: "remote" in app.board.when, "the first read", seconds=120)
                await until(pilot, lambda: app.peer_rows and any(k.startswith("peer\0") for k, _ in app.shown), "Lab's rows")
                for step in steps:
                    await step(app, pilot, bridge)
        finally:
            await bridge.stop()
    asyncio.run(go())
    return ran


def select_key(app, key):
    table = app.board_screen.query_one(grove_tui.DataTable)
    table.move_cursor(row=[k for k, _ in app.shown].index(key), animate=False)


LAB_ROW = "peer\0Lab\0local\0app\0/home/me/dev/app/GH-12-Widget"


def test_the_board_shows_another_machine_and_m_picks_one(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def look(app, pilot, bridge):
        table = app.board_screen.query_one(grove_tui.DataTable)
        seen["columns"] = [str(c.label) for c in table.columns.values()]
        rows = {k: [str(c) for c in cells] for k, cells in app.shown}
        seen["lab"] = rows[LAB_ROW]
        seen["head"] = rows["peerrepo\0Lab\0app"][0]
        seen["info"] = str(app.board_screen.query_one("#info").render())
        select_key(app, LAB_ROW)
        await pilot.pause(0.1)
        seen["detail"] = str(app.board_screen.query_one("#detail").render())
        await pilot.press("M")  # this machine only
        await pilot.pause(0.1)
        seen["here"] = [k for k, _ in app.shown]
        await pilot.press("M")  # Lab only
        await pilot.pause(0.1)
        seen["only_lab"] = [k for k, _ in app.shown]
        await pilot.press("M")  # every machine again
        await pilot.pause(0.1)
        seen["all"] = [k for k, _ in app.shown]
    drive_linked(sb, grove_mod, monkeypatch, [look])
    assert seen["columns"][0] == "MACHINE"
    lab = seen["lab"]
    assert lab[0] == "Lab" and "GH-12-Widget" in lab[1] and lab[2] == "in review" and "#40 open ✓ 3/3 approved" in lab[8]
    assert seen["head"] == "▾ Lab · app (1)"
    assert "● Lab 1" in seen["info"] and "(here)" in seen["info"]
    assert "on Lab" in seen["detail"] and "Enter shows it here" in seen["detail"]
    assert not any(k.startswith("peer") for k in seen["here"]) and any(k.startswith("demo\0") for k in seen["here"])
    assert all(k.startswith("peer") for k in seen["only_lab"])
    assert any(k.startswith("peer") for k in seen["all"]) and any(k.startswith("demo\0") for k in seen["all"])


def test_enter_streams_a_remote_pane_and_types_into_it(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    async def go(app, pilot, bridge):
        select_key(app, LAB_ROW)
        await pilot.press("enter")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.PaneScreen), "the pane screen")
        await until(pilot, lambda: "hello from the lab" in str(app.screen.query_one("#pane-term").render()), "the frame drawn")
        assert bridge.sent("watch")[0]["pane"] == "w1:p1"
        await pilot.press(*"run the tests")
        await pilot.press("enter")
        await until(pilot, lambda: bridge.sent("send"), "the text sent")
        seen["send"] = bridge.sent("send")[0]
        await pilot.press("tab")   # keys straight to the pane
        await pilot.press("down", "escape", "1")
        await until(pilot, lambda: len(bridge.sent("keys")) == 3, "the keys sent")
        seen["keys"] = [m["keys"] for m in bridge.sent("keys")]
        assert isinstance(app.screen, grove_tui.PaneScreen)  # Esc went to the pane, not back
        await pilot.press("tab", "escape")  # back to typing, then back to the board
        await until(pilot, lambda: app.screen is app.board_screen, "the board again")
        await until(pilot, lambda: bridge.sent("unwatch"), "unwatch")
    drive_linked(sb, grove_mod, monkeypatch, [go])
    assert seen["send"]["text"] == "run the tests" and seen["send"]["submit"] is True and seen["send"]["pane"] == "w1:p1"
    assert seen["keys"] == [["down"], ["esc"], ["1"]]


def test_keys_on_a_remote_row_act_there(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    merged = bridge_row(id="local\0app\0/home/me/dev/app/quick-Done", folder="quick-Done", kind="quick", state="done",
                        workspace=None, ticket="", ticketUrl="",
                        pr={"number": 41, "state": "MERGED", "draft": False, "decision": "", "url": "https://example.invalid/pull/41",
                            "title": "Done", "checks": {}})
    seen = {}

    async def go(app, pilot, bridge):
        select_key(app, LAB_ROW)
        await pilot.press("o")
        await until(pilot, lambda: ["browse", "https://example.invalid/pull/40"] in ran_argv(app), "the PR opened")
        await pilot.press("c")
        seen["park"] = await confirm(app, pilot)
        await until(pilot, lambda: bridge.sent("grove.do"), "grove close there")
        await pilot.press("f")
        seen["finish"] = await confirm(app, pilot)
        await until(pilot, lambda: bridge.sent("send"), "/finish-ticket typed")
        seen["finish_sent"] = bridge.sent("send")[0]
        select_key(app, "peer\0Lab\0local\0app\0/home/me/dev/app/quick-Done")
        await pilot.press("x")
        seen["remove"] = await confirm(app, pilot)
        await until(pilot, lambda: len(bridge.sent("grove.do")) == 2, "grove remove there")
        await pilot.press("n")
        await pick(app, pilot, "Lab")
        await pick(app, pilot, "app")
        await pick(app, pilot, "quick")
        await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "the ShortName")
        app.screen.query_one(grove_tui.Input).value = "Polish"
        await pilot.press("enter")
        await until(pilot, lambda: len(bridge.sent("grove.do")) == 3, "grove new-quick there")
        seen["do"] = [{k: v for k, v in m.items() if k != "id"} for m in bridge.sent("grove.do")]

    def ran_argv(app):
        return app.run_blocking.argv
    ran = drive_linked(sb, grove_mod, monkeypatch, [go], bridge_kw={"rows": [bridge_row(), merged]})
    assert seen["do"] == [
        {"t": "grove.do", "action": "close", "grove": "local", "repo": "app", "folder": "GH-12-Widget"},
        {"t": "grove.do", "action": "remove", "grove": "local", "repo": "app", "folder": "quick-Done"},
        {"t": "grove.do", "action": "new-quick", "grove": "local", "repo": "app", "name": "Polish"},
    ]
    assert seen["finish_sent"]["text"] == "/finish-ticket" and seen["finish_sent"]["clear"] is True
    assert "on Lab" in seen["park"] and "on Lab" in seen["remove"]
    # Nothing ran on this machine: every one of them went to Lab's bridge.
    assert [a for a in ran.argv if a[0] != "browse"] == []


# --- grove machine add / list / remove ------------------------------------------------

class GatedBridge:
    """A bridge's door: answers the upgrade with a status (401, 403) or sends one given first message."""

    def __init__(self, status=None, first=None):
        self.status, self.first, self.server = status, first, None

    async def start(self):
        async def gate(connection, request):
            if self.status:
                return connection.respond(self.status, "login not allowed: allow it with grove bridge setup --allow\n")
        async def handle(ws):
            if self.first is not None:
                await ws.send(json.dumps(self.first))
            await asyncio.sleep(1)
        self.server = await websockets.serve(handle, "127.0.0.1", 0, process_request=gate)
        return self

    @property
    def port(self) -> int:
        return self.server.sockets[0].getsockname()[1]

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


def test_machine_add_reads_the_bridge_and_writes_the_entry_beside_the_others(tmp_path):
    path = tmp_path / "peers.local.json"
    original = {"peers": [{"name": "Desk", "url": "desk.example.ts.net:7341", "color": "#a07ce0", "note": "kept", "enabled": False}],
                "other": [1, 2]}
    path.write_text(json.dumps(original))

    async def go():
        bridge = await FakeBridge().start()
        url, info = await gp.probe(bridge.url)
        assert (url, info["name"], info["protocol"]) == (bridge.url, "Lab", 1)
        peer = gp.add_machine(path, bridge.url, info, url)
        await bridge.stop()
        return peer
    peer = asyncio.run(go())
    data = json.loads(path.read_text())
    assert data["other"] == [1, 2] and data["peers"][0] == original["peers"][0]       # nothing else touched, unknown keys too
    assert data["peers"][1]["name"] == "Lab" and data["peers"][1]["url"].startswith("ws://127.0.0.1:")
    assert data["peers"][1]["color"] in gp.PALETTE and data["peers"][1]["color"] != "#a07ce0" and data["peers"][1]["badge"] == "Lab"
    assert peer.name == "Lab" and [p.name for p in gp.load_peers(path)[0]] == ["Desk", "Lab"]


def test_machine_add_creates_the_file_and_names_the_machine(tmp_path):
    path = tmp_path / "sub" / "peers.local.json"
    gp.add_machine(path, "lab.example.ts.net", {}, "wss://lab.example.ts.net/ws")                       # the host's first label
    gp.add_machine(path, "x.example.ts.net", {"name": "Bridge name"}, "wss://x.example.ts.net/ws")       # the bridge's name
    gp.add_machine(path, "y.example.ts.net", {"name": "ignored"}, "wss://y.example.ts.net/ws", name="Mine")  # --name wins
    assert [p["name"] for p in json.loads(path.read_text())["peers"]] == ["lab", "Bridge name", "Mine"]


def test_machine_add_refuses_a_duplicate_and_leaves_the_file_alone(tmp_path):
    path = tmp_path / "peers.local.json"
    gp.add_machine(path, "lab.example.ts.net", {"name": "Lab"}, "wss://lab.example.ts.net/ws")
    before = path.read_text()
    with pytest.raises(gp.Refused, match="linked already"):
        gp.add_machine(path, "other.example.ts.net", {"name": "lab"}, "wss://other.example.ts.net/ws")      # the name
    with pytest.raises(gp.Refused, match="linked already"):
        gp.add_machine(path, "https://lab.example.ts.net", {"name": "Else"}, "wss://lab.example.ts.net/ws")  # the address
    path.write_text('{"nope": 1}')
    with pytest.raises(gp.Refused, match="fix it first"):
        gp.add_machine(path, "z.example.ts.net", {"name": "Z"}, "wss://z.example.ts.net/ws")
    assert path.read_text() == '{"nope": 1}' and before.count("Lab") == 2


def test_machine_add_says_what_is_wrong(monkeypatch):
    async def go():
        door = await GatedBridge(status=403).start()
        with pytest.raises(gp.Refused, match=r"does not let this login in.*403.*allow"):
            await gp.probe(door.url)
        await door.stop()
        old = await GatedBridge(first={"t": "bridge", "bridge": {"protocol": 0}}).start()
        with pytest.raises(gp.Refused, match="too old"):
            await gp.probe(old.url)
        await old.stop()
        notbridge = await GatedBridge(first={"t": "hello"}).start()
        with pytest.raises(gp.Refused, match="not a grove bridge"):
            await gp.probe(notbridge.url)
        await notbridge.stop()
        gone = await GatedBridge().start()
        url = gone.url
        await gone.stop()
        with pytest.raises(gp.Refused, match=r"nothing answers at .*Is `grove bridge` running"):
            await gp.probe(url)
    asyncio.run(go())
    with pytest.raises(gp.Refused, match="not an address"):
        gp.address_candidates("not an address!")


def test_machine_add_tries_the_bridge_port_when_the_address_has_none(monkeypatch):
    assert gp.address_candidates("lab.example.ts.net") == ["wss://lab.example.ts.net/ws", "wss://lab.example.ts.net:7341/ws"]
    assert gp.address_candidates("lab.example.ts.net:9000") == ["wss://lab.example.ts.net:9000/ws"]
    async def go():
        bridge = await FakeBridge().start()
        port = bridge.server.sockets[0].getsockname()[1]
        monkeypatch.setattr(gp, "DEFAULT_PORT", port)
        url, info = await gp.probe("ws://127.0.0.1")           # nothing answers on 80: the bridge's own port does
        assert url == f"ws://127.0.0.1:{port}/ws" and info["name"] == "Lab"
        await bridge.stop()
    asyncio.run(go())


def test_machine_remove_and_list_say_who_answers(tmp_path):
    path = tmp_path / "peers.local.json"

    async def go():
        up = await FakeBridge().start()
        path.write_text(json.dumps({"peers": [{"name": "Lab", "url": up.url, "extra": 1}, {"name": "Gone", "url": "ws://127.0.0.1:9/ws"},
                                              {"name": "Off", "url": up.url, "enabled": False}]}))
        peers = gp.load_peers(path)[0]
        seen = await gp.reachable([p for p in peers if p.enabled])
        await up.stop()
        return seen
    seen = asyncio.run(go())
    assert seen["Lab"] == "" and "nothing answers" in seen["Gone"] and "Off" not in seen
    assert gp.remove_machine(path, "gone") == "Gone"
    assert json.loads(path.read_text())["peers"][0] == {"name": "Lab", "url": json.loads(path.read_text())["peers"][0]["url"], "extra": 1}
    with pytest.raises(gp.Refused, match="linked: Lab, Off"):
        gp.remove_machine(path, "Gone")


def test_grove_machine_command(grove_mod, tmp_path, monkeypatch, capsys):
    path = tmp_path / "peers.local.json"
    monkeypatch.setenv("GROVE_PEERS", str(path))
    ready, stop = threading.Event(), threading.Event()
    box = {}

    def serve():  # a fake bridge in its own loop, so the command can run its own
        async def go():
            bridge = await FakeBridge().start()
            box["url"] = bridge.url
            ready.set()
            while not stop.is_set():
                await asyncio.sleep(0.05)
            await bridge.stop()
        asyncio.run(go())
    thread = threading.Thread(target=serve)
    thread.start()
    try:
        assert ready.wait(10)
        assert grove_mod.main(["machine", "list"]) == 0 and "No machine is linked" in capsys.readouterr().out
        assert grove_mod.main(["machine", "add", box["url"], "--name", "Box"]) == 0
        assert "Linked Box" in capsys.readouterr().out
        assert grove_mod.main(["machine", "add", box["url"]]) != 0          # a duplicate
        assert grove_mod.main(["machine", "list"]) == 0
        assert "Box" in (listed := capsys.readouterr().out) and "reachable" in listed and "not reachable" not in listed
        assert grove_mod.main(["machine", "remove", "Box"]) == 0
    finally:
        stop.set()
        thread.join()
    assert json.loads(path.read_text()) == {"peers": []}


def test_m_with_no_machine_asks_for_an_address_and_links_it(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    peers = sb.root / "no-peers.json"
    monkeypatch.setenv("GROVE_PEERS", str(peers))
    seen = {}

    async def go():
        bridge = await FakeBridge().start()
        app = grove_tui.GroveTui(grove_mod)
        try:
            async with app.run_test(size=(160, 50)) as pilot:
                await until(pilot, lambda: "remote" in app.board.when, "the first read", seconds=120)
                assert not app.links
                await pilot.press("M")
                await until(pilot, lambda: isinstance(app.screen, grove_tui.Ask), "the prompt")
                seen["title"] = str(app.screen.query_one(".title").render())
                app.screen.query_one(grove_tui.Input).value = bridge.url
                await pilot.press("enter")
                await until(pilot, lambda: app.peer_rows and any(k.startswith("peer\0") for k, _ in app.shown), "Lab's rows")
                seen["links"] = list(app.links)
        finally:
            await bridge.stop()
    asyncio.run(go())
    assert "tailnet address" in seen["title"] and seen["links"] == ["Lab"]
    assert [p["name"] for p in json.loads(peers.read_text())["peers"]] == ["Lab"]


def test_enter_focuses_a_machine_saved_in_herdr_off_the_ui_thread(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    seen = {}

    def opened(label, repo, folder):
        seen["thread"] = threading.current_thread()
        seen["args"] = (label, repo, folder)
        return True
    monkeypatch.setattr(grove_mod, "herdr_bin", lambda: "herdr")
    monkeypatch.setattr(grove_mod, "herdr_machine_of", lambda name, labels=None: name)
    monkeypatch.setattr(grove_mod, "herdr_machine_open", opened)

    async def go(app, pilot, bridge):
        select_key(app, LAB_ROW)
        await pilot.press("enter")
        await until(pilot, lambda: "thread" in seen, "herdr asked")
        await pilot.pause(0.2)
        assert not isinstance(app.screen, grove_tui.PaneScreen)  # no pane streamed
        seen["ui"] = threading.current_thread()
    drive_linked(sb, grove_mod, monkeypatch, [go])
    assert seen["args"] == ("Lab", "app", "GH-12-Widget")
    assert seen["thread"] is not seen["ui"]
