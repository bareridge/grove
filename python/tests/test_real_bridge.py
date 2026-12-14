"""The client against the real bridge (bun test/serve-fake-bridge.ts: the daemon's own code
over a fake herdr and a made-up grove). Skipped where bun isn't installed."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from grove_bridge_client import BridgeClient, BridgeError, frame_bytes, schema

ROOT = Path(__file__).resolve().parents[2]
BUN = shutil.which("bun")
pytestmark = pytest.mark.skipif(not BUN or not (ROOT / "node_modules").exists(), reason="needs bun and `bun install` in the repo")


@pytest.fixture(scope="module")
def bridge_url():
    p = subprocess.Popen([BUN, "test/serve-fake-bridge.ts"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        line = p.stdout.readline()
        assert line, "the bridge didn't start"
        yield f"ws://127.0.0.1:{json.loads(line)['port']}/ws"
    finally:
        p.stdin.close()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def test_a_session_with_the_real_bridge(bridge_url):
    async def go():
        got = []
        async with BridgeClient.connect(bridge_url) as b:
            b.on("*", got.append)
            assert b.info["name"] == "Fake" and b.info["protocol"] == 1 and b.info["extensions"] == []
            schema.validate_info(b.info)
            for _ in range(300):
                if b.session.get("connected"):
                    break
                await asyncio.sleep(0.01)
            pane = b.panes[0]["pane_id"]
            await b.grove_watch()
            for _ in range(300):
                if b.board:
                    break
                await asyncio.sleep(0.01)
            assert b.rows and b.rows[0]["grove"] == b.groves[0]["id"]
            # Herdr pane output: the stream's first frame is a whole screen.
            frames = asyncio.get_running_loop().create_future()
            b.on("frame", lambda m: frames.done() or frames.set_result(m))
            await b.watch(pane, 80, 24)
            first = await asyncio.wait_for(frames, 5)
            assert first["full"] is True and isinstance(frame_bytes(first), bytes)
            await b.unwatch()
            assert (await b.send_text(pane, "hello", submit=True))["t"] == "ok"
            await b.press(pane, ["esc"])
            with pytest.raises(BridgeError, match="no such pane"):
                await b.send_text("w99:p1", "x")
            # A grove action is run, or refused by the bridge with its reason.
            r = await b.grove_do("open", b.groves[0]["id"], repo="no-such-repo", folder="x")
            assert r["ok"] is False and r["out"]
            # The mobile extension isn't loaded: its messages are unknown.
            with pytest.raises(BridgeError, match="unknown message notify.get"):
                await b.ask({"t": "notify.get"})
        for m in got:
            schema.validate_from_bridge(m)

    asyncio.run(asyncio.wait_for(go(), 30))
