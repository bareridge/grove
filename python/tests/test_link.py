import asyncio
import socket

import pytest

from grove_bridge_client import BridgeLink, ConnectionLost

from fake_bridge import FakeBridge, until


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 15))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_reconnects_and_asks_again_for_what_was_open():
    async def go():
        fake = await FakeBridge().start()
        changes = []
        link = BridgeLink(fake.url, on_change=lambda: changes.append(link.status), backoff=(0.05, 0.2))
        task = asyncio.ensure_future(link.run())
        await until(lambda: link.status == "online" and link.client and link.client.board)
        await link.watch("w1:p1", 100, 30)
        await fake.drop_all()
        await until(lambda: fake.connections == 2 and link.status == "online")
        await until(lambda: [m["t"] for m in fake.got].count("watch") == 2)
        assert [m["t"] for m in fake.got] == ["grove.watch", "watch", "grove.watch", "watch"]
        assert fake.got[-1] == {"t": "watch", "pane": "w1:p1", "cols": 100, "rows": 30}
        assert "offline" in changes and changes[-1] == "online"
        await link.unwatch()
        link.stop()
        await task
        await fake.stop()

    run(go())


def test_offline_until_the_bridge_comes_then_online():
    async def go():
        port = free_port()
        link = BridgeLink(f"ws://127.0.0.1:{port}/ws", backoff=(0.05, 0.1))
        task = asyncio.ensure_future(link.run())
        await until(lambda: link.status == "offline")
        with pytest.raises(ConnectionLost, match="offline"):
            link.online
        fake = await FakeBridge().start(port)
        await until(lambda: link.status == "online")
        assert link.online.info["name"] == "Box"
        link.stop()
        await task
        await fake.stop()

    run(go())


def test_refused_is_said_and_waits_long():
    async def go():
        fake = await FakeBridge(refuse=401).start()
        link = BridgeLink(fake.url, backoff=(0.05, 0.1))
        task = asyncio.ensure_future(link.run())
        await until(lambda: link.status == "refused")
        assert link.error.startswith("401")
        await asyncio.sleep(0.3)
        assert fake.connections == 0  # refused at the upgrade, and not hammered
        link.stop()
        await task
        await fake.stop()

    run(go())
