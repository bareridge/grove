import asyncio

import pytest

from grove_bridge_client import BridgeClient, BridgeError, ConnectionLost, Refused, TooOld, Unanswered, bridge_url, frame_bytes, valid_key

from fake_bridge import FakeBridge, until


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def test_connects_and_keeps_what_the_bridge_said():
    async def go():
        fake = await FakeBridge().start()
        async with BridgeClient.connect(fake.url) as b:
            assert b.info["name"] == "Box" and b.info["protocol"] == 1
            await until(lambda: b.session)
            assert b.version == "a1b2c3d"
            assert [p["pane_id"] for p in b.panes_of("w1")] == ["w1:p1", "w1:p2"]  # the agent first
            assert b.pane("w1:p2")["name"] == "shell" and b.pane("nope") is None
            await b.grove_watch()
            await until(lambda: b.board)
            assert b.rows[0]["folder"] == "quick-Example"
            assert b.grove_info("local")["name"] == "Box"
            assert (await b.bridge_get())["machine"] == "box"
        await fake.stop()

    run(go())


def test_iterates_every_message_in_order_starting_with_bridge():
    async def go():
        fake = await FakeBridge().start()
        b = await BridgeClient.connect(fake.url)
        seen = []
        handled = []
        remove = b.on("frame", handled.append)
        await b.watch("w1:p1", 80, 24)
        async for m in b:
            seen.append(m["t"])
            if m["t"] == "frame":
                assert frame_bytes(m) == b"hi"
                break
        assert seen == ["bridge", "session", "frame"]
        assert fake.got[-1] == {"t": "watch", "pane": "w1:p1", "cols": 80, "rows": 24}
        assert len(handled) == 1
        remove()
        remove()  # twice is fine
        await b.close()
        await fake.stop()

    run(go())


def test_answers_are_matched_and_errors_raised():
    async def go():
        fake = await FakeBridge().start()
        async with BridgeClient.connect(fake.url) as b:
            assert (await b.send_text("w1:p1", "hi", submit=True, once="k1"))["t"] == "ok"
            assert fake.got[-1] == {"t": "send", "pane": "w1:p1", "text": "hi", "submit": True, "once": "k1", "id": fake.got[-1]["id"]}
            with pytest.raises(BridgeError, match="no such pane"):
                await b.send_text("w9:p9", "hi")
            await b.press("w1:p1", ["shift+tab", "enter"])
            with pytest.raises(ValueError):
                await b.press("w1:p1", ["Shift+Tab"])
            with pytest.raises(ValueError):
                await b.press("w1:p1", [])
            r = await b.grove_do("open", "local", repo="app", folder="quick-Example")
            assert r["ok"] is True and r["out"] == "done"
            r = await b.grove_do("open", "local", repo="nope", folder="x")
            assert r == {**r, "ok": False, "out": "Unknown repo."}
            with pytest.raises(BridgeError, match="isn't on the board"):
                await b.epic("PROJ-1", "local")
            assert (await b.tickets())["tickets"] == []
            assert (await b.commands("w1:p1"))[0]["name"] == "clear"
            # An error answer to grove.do (a bridge without it) is a refusal too, not an exception.
            fake.answer = lambda m: [{"t": "error", "id": m.get("id"), "message": "unknown message grove.do"}]
            assert (await b.grove_do("prune"))["out"] == "unknown message grove.do"
            fake.answer = lambda m: []
            with pytest.raises(Unanswered):
                await b.request({"t": "silent"}, timeout=0.2)
        await fake.stop()

    run(go())


def test_a_dropped_connection_fails_what_waits():
    async def go():
        fake = await FakeBridge().start()
        b = await BridgeClient.connect(fake.url)
        fake.answer = lambda m: []
        waiting = asyncio.ensure_future(b.request({"t": "silent"}, timeout=5))
        await until(lambda: fake.got)
        await fake.drop_all()
        with pytest.raises(ConnectionLost):
            await waiting
        await b.wait_closed()
        assert b.closed
        with pytest.raises(ConnectionLost):
            await b.send({"t": "refresh"})
        await fake.stop()

    run(go())


def test_refused_too_old_and_offline():
    async def go():
        refused = await FakeBridge(refuse=403).start()
        with pytest.raises(Refused) as e:
            await BridgeClient.connect(refused.url)
        assert e.value.status == 403
        await refused.stop()

        old = await FakeBridge(first={"t": "session", "view": {"connected": True, "panes": []}}).start()
        with pytest.raises(TooOld):
            await BridgeClient.connect(old.url)
        await old.stop()

        future = await FakeBridge(first={"t": "bridge", "bridge": {"protocol": 0}}).start()
        with pytest.raises(TooOld, match="protocol 0"):
            await BridgeClient.connect(future.url)
        await future.stop()

        with pytest.raises(OSError):
            await BridgeClient.connect(f"ws://127.0.0.1:{refused.port}/ws")

    run(go())


def test_extensions():
    async def go():
        fake = await FakeBridge().start()
        async with BridgeClient.connect(fake.url) as b:
            assert not b.has_extension("mobile")
            b.info = {**b.info, "extensions": ["mobile"]}
            assert b.has_extension("mobile")
            b.info = {k: v for k, v in b.info.items() if k != "extensions"}
            assert b.has_extension("mobile") and not b.has_extension("other")  # from before extensions: mobile ran
        await fake.stop()

    run(go())


def test_bridge_url():
    assert bridge_url("box.example.ts.net") == "wss://box.example.ts.net/ws"
    assert bridge_url("https://box.example.ts.net") == "wss://box.example.ts.net/ws"
    assert bridge_url("https://box.example.ts.net:8443/") == "wss://box.example.ts.net:8443/ws"
    assert bridge_url("ws://127.0.0.1:7341") == "ws://127.0.0.1:7341/ws"
    assert bridge_url("wss://box/other") == "wss://box/other"
    assert bridge_url("ftp://box") == "" and bridge_url("not a url") == ""


def test_valid_key():
    for k in ("a", "9", "ctrl+c", "shift+tab", "ctrl+alt+delete", "f1", "f12", "enter", "esc"):
        assert valid_key(k), k
    for k in ("A", "ctrl+", "f123", "hyper+a", "", None, 3):
        assert not valid_key(k), k


def test_usage_summary_and_merging_machines():
    from grove_bridge_client import cache_hit_rate, merge_usage

    async def go():
        fake = await FakeBridge().start()
        async with BridgeClient.connect(fake.url) as b:
            u = await b.usage_summary(days=3)
            assert u["machine"] == "Box" and u["days"] == 3 and u["total"]["cacheRead"] == 90
        await fake.stop()
        return u

    a = run(go())
    other = {**a, "machine": "Lab", "since": "2026-12-06", "limits": {"fiveHour": {"pct": 40}}, "byDay": [{"day": "2026-12-12", **a["total"]}], "unpriced": ["x-model"]}
    merged = merge_usage([a, other, {"t": "usage", "machine": "Down", "error": "nope"}])
    assert merged["machines"] == ["Box", "Lab"] and merged["since"] == "2026-12-06"
    assert merged["total"] == {"input": 20, "output": 10, "cacheRead": 180, "cacheCreate": 0, "responses": 4, "costUsd": 1.0}
    assert [d["day"] for d in merged["byDay"]] == ["2026-12-12", "2026-12-13"]
    assert merged["byAgent"][0]["agent"] == "claude" and merged["byAgent"][0]["input"] == 20
    assert merged["limits"] == {"Lab": {"fiveHour": {"pct": 40}}} and merged["unpriced"] == ["x-model"]
    assert merged["errors"] == [{"machine": "Down", "error": "nope"}]
    assert cache_hit_rate(merged["total"]) == 0.9 and cache_hit_rate({}) is None
    assert "byAccount" not in merged
    row = {"agent": "claude", "account": "work", "name": "work", **a["total"], "today": a["today"]}
    old, new = ({"at": n, "windows": [{"id": "fiveHour", "pct": n}]} for n in (1, 2))
    split = merge_usage([{**a, "byAccount": [{**row, "limits": new}]}, {**other, "byAccount": [{**row, "limits": old}]}])
    [work] = split["byAccount"]
    assert work["input"] == 2 * a["total"]["input"] and work["today"]["input"] == 2 * a["today"]["input"] and work["limits"] == new


def test_upload_file():
    async def go():
        fake = await FakeBridge().start()
        async with BridgeClient.connect(fake.url) as b:
            a = await b.upload_file(b"\x89PNG\r\n\x1a\n", "shot.png", pane="w1:p1")
            assert a["t"] == "files.uploaded" and a["bytes"] == 8 and a["path"].endswith("/.grove/attachments/20261213093000-1a2b-shot.png")
            sent = [m for m in fake.got if m.get("t") == "files.upload"]
            assert sent[-1]["data"] == "iVBORw0KGgo=" and sent[-1]["pane"] == "w1:p1"
            with pytest.raises(BridgeError):
                await b.upload_file(b"x", "a.txt", pane="w9:p9")
            with pytest.raises(ValueError):
                await b.upload_file(b"x", "a.txt", repo="demo")
        await fake.stop()

    run(go())
