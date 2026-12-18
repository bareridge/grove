"""A typed secret waiting on this machine's bridge is pinned on the board, and Enter opens the page to type it on."""
from __future__ import annotations

import sys

from conftest import CHECKOUT, until  # noqa: F401
from fake_board import fake_board_world
from test_board import fakes, grove_mod  # noqa: F401 (fixtures)
from test_tui_actions import drive

sys.path.insert(0, str(CHECKOUT))
import grove_secret  # noqa: E402
import grove_tui  # noqa: E402

LINK = "https://box.example.ts.net/secret/0b3c1f9e-6a41-4c52-9a5e-1d2f3a4b5c6d"
REQ = {"id": "0b3c1f9e-6a41-4c52-9a5e-1d2f3a4b5c6d", "name": "TOKEN", "label": "Token", "worktree": "repo/GH-5-x", "agent": "claude", "expires": 1, "url": LINK}


def test_a_waiting_request_is_pinned_and_enter_opens_its_link(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)
    monkeypatch.setattr(grove_secret, "pending_requests", lambda sock=None: [REQ])
    opened = []
    monkeypatch.setattr(grove_tui, "open_url", lambda url: opened.append(url) or True)

    async def go(app, pilot):
        await until(pilot, lambda: any(k.startswith("secret\0") for k, _ in app.shown), "the pinned request")
        keys = [k for k, _ in app.shown]
        assert keys[0] == f"secret\0{REQ['id']}"
        text = " ".join(app.shown[0][1])
        assert "TOKEN" in text and "repo/GH-5-x" in text
        app.board_screen.query_one(grove_tui.DataTable).move_cursor(row=0, animate=False)
        await pilot.pause(0.1)
        detail = str(app.board_screen.query_one("#detail").render())
        assert "TOKEN is waiting for a value" in detail and "Nothing matches" not in detail and "No open worktrees" not in detail
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert opened == [LINK]

    drive(grove_mod, [go])


def test_nothing_is_pinned_without_a_request_or_a_bridge(sb, grove_mod, fakes, monkeypatch):
    fake_board_world(sb, grove_mod, fakes, monkeypatch)

    def boom(sock=None):
        raise OSError("no bridge")
    monkeypatch.setattr(grove_secret, "pending_requests", boom)

    async def go(app, pilot):
        assert not any(k.startswith("secret\0") for k, _ in app.shown)

    drive(grove_mod, [go])


def test_pending_requests_keeps_only_well_formed_links(tmp_path, monkeypatch):
    replies = {"requests": [REQ, {**REQ, "id": "x", "url": "http://box.example.ts.net/secret/" + REQ["id"]}, {**REQ, "url": "https://evil.example.com/x"}, {"name": "A"}]}
    monkeypatch.setattr(grove_secret, "_exchange", lambda *a, **k: {"ok": True, **replies})
    assert [r["url"] for r in grove_secret.pending_requests()] == [LINK]
    monkeypatch.setattr(grove_secret, "_exchange", lambda *a, **k: (_ for _ in ()).throw(grove_secret.SecretError("down")))
    assert grove_secret.pending_requests() == []


def test_a_linked_peers_request_keeps_its_page_on_this_bridge(monkeypatch, capsys):
    page = "https://box.example.ts.net/secret/link/0a1b2c3d/" + REQ["id"]
    replies = {"requests": [REQ, {**REQ, "url": page, "linked": True, "machine": "node"}, {**REQ, "url": "https://box.example.ts.net/secret/link/nothex!!/" + REQ["id"], "linked": True}]}
    monkeypatch.setattr(grove_secret, "_exchange", lambda *a, **k: {"ok": True, **replies})
    rows = grove_secret.pending_requests()
    assert [r["url"] for r in rows] == [LINK, page]
    assert "linked" not in rows[0] and rows[1]["linked"] is True and rows[1]["machine"] == "node"


def test_secret_passkeys_names_the_origin_of_a_linked_one(monkeypatch, capsys):
    keys = [{"id": "passkey-a", "name": "Desk"}, {"id": "linked-b", "name": "Desk", "origin": "https://box.example.ts.net"}]
    monkeypatch.setattr(grove_secret, "_simple", lambda *a, **k: {"ok": True, "passkeys": keys})
    assert grove_secret.main_passkeys(None) == 0
    assert capsys.readouterr().out.splitlines() == ["passkey-a\tDesk", "linked-b\tDesk\tlinked https://box.example.ts.net"]
