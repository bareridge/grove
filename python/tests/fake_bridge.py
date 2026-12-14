"""A made-up bridge: a real WebSocket server on 127.0.0.1 that speaks enough of v1 to test
the client. Every message it gets is kept in `got`; `answer` decides the replies."""
from __future__ import annotations

import asyncio
import base64
import json
from typing import Any, Callable, Dict, List, Optional

from websockets.asyncio.server import serve

INFO = {
    "protocol": 1, "name": "Box", "machine": "box", "version": "a1b2c3d", "channel": "stable",
    "herdr": {"connected": True, "version": "0.9.5", "error": ""}, "extensions": [],
    "groves": [{"id": "local", "name": "Box", "color": "", "herdr": True, "herdrError": "", "error": "", "read": True,
                "unsupported": False, "features": {}, "version": "", "contracts": None}],
}
PANE = {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "workspace": "quick-Example", "tab": "1",
        "name": "Claude", "agent": "Claude", "agent_id": "claude", "status": "blocked"}
SHELL = {**PANE, "pane_id": "w1:p2", "name": "shell", "agent": None, "status": "idle"}
ROW = {"id": "local\u0000app/quick-Example", "grove": "local", "repo": "app", "folder": "quick-Example", "workspace": "w1", "state": "active"}


class FakeBridge:
    def __init__(self, first: Optional[dict] = None, refuse: Optional[int] = None):
        self.first = first if first is not None else {"t": "bridge", "bridge": INFO}
        self.refuse = refuse
        self.got: List[dict] = []
        self.conns: list = []
        self.connections = 0
        self.answer: Callable[[dict], List[dict]] = self.default_answer
        self.server = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    async def start(self, port: int = 0) -> "FakeBridge":
        async def process_request(connection, request):
            if self.refuse:
                return connection.respond(self.refuse, "Forbidden\n")
            return None

        self.server = await serve(self.handle, "127.0.0.1", port, process_request=process_request)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        self.server.close()
        await self.server.wait_closed()

    async def drop_all(self) -> None:
        for ws in list(self.conns):
            await ws.close()

    async def handle(self, ws) -> None:
        self.connections += 1
        self.conns.append(ws)
        try:
            await ws.send(json.dumps(self.first))
            await ws.send(json.dumps({"t": "session", "version": "a1b2c3d", "view": {"connected": True, "panes": [SHELL, PANE]}}))
            async for raw in ws:
                msg = json.loads(raw)
                self.got.append(msg)
                for out in self.answer(msg):
                    await ws.send(json.dumps(out))
        except Exception:  # noqa: BLE001 - the client went
            pass
        finally:
            self.conns.remove(ws)

    def default_answer(self, m: dict) -> List[dict]:
        t, rid = m.get("t"), m.get("id")
        if t == "grove.watch":
            return [{"t": "grove", "groves": INFO["groves"], "board": {"groveName": "Box", "at": 1, "remote": True, "herdr": True, "rows": [ROW], "reviews": [], "mine": [], "notes": []}}]
        if t == "bridge.get":
            return [{"t": "bridge", "bridge": INFO}]
        if t == "watch":
            return [{"t": "frame", "pane": m["pane"], "full": True, "width": 80, "height": 24, "bytes": "aGk="}]
        if t in ("send", "keys", "choose", "space.create"):
            if m.get("pane", "w1:p1") != "w1:p1":
                return [{"t": "error", "id": rid, "message": "no such pane"}]
            return [{"t": "ok", "id": rid}]
        if t == "grove.do":
            ok = m.get("repo") == "app"
            return [{"t": "grove.result", "id": rid, "action": m["action"], "grove": m.get("grove"), "ok": ok, "out": "done" if ok else "Unknown repo."}]
        if t == "epic.get":
            return [{"t": "epic", "epic": m["epic"], "grove": m.get("grove", ""), "error": "That epic isn't on the board."}]
        if t == "tickets.list":
            return [{"t": "tickets", "repos": [], "tickets": [], "errors": []}]
        if t == "usage.summary":
            b = {"input": 10, "output": 5, "cacheRead": 90, "cacheCreate": 0, "responses": 2, "costUsd": 0.5}
            return [{"t": "usage", "id": rid, "machine": "Box", "days": m.get("days", 7), "since": "2026-12-07", "today": b, "total": b, "byDay": [{"day": "2026-12-13", **b}], "byAgent": [{"agent": "claude", **b}], "byModel": [], "byRepo": [], "byWorktree": [], "unpriced": []}]
        if t == "files.upload":
            if m.get("pane", "w1:p1") != "w1:p1":
                return [{"t": "error", "id": rid, "message": "no such pane"}]
            name = f"20261213093000-1a2b-{m['name']}"
            path = f"/home/me/dev/demo/quick-Thing/.grove/attachments/{name}"
            size = len(base64.b64decode(m["data"]))
            return [{"t": "files.uploaded", "id": rid, "grove": "local", "repo": "demo", "folder": "quick-Thing", "path": path, "relative": f".grove/attachments/{name}", "name": name, "bytes": size, "type": "image/png", "image": True}]
        if t == "commands":
            return [{"t": "commands", "pane": m["pane"], "commands": [{"name": "clear", "description": "", "kind": "builtin"}]}]
        if t == "silent":
            return []
        return [{"t": "error", "id": rid, "message": f"unknown message {t}"}]


async def until(pred: Callable[[], Any], timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if pred():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")
