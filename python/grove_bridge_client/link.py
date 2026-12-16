"""A bridge kept connected: reconnects with backoff, and says how it is.

    link = BridgeLink("wss://box.example.ts.net/ws", on_change=redraw)
    task = asyncio.ensure_future(link.run())
    ...
    link.status          # "connecting", "online", "offline", "refused" or "too old"
    link.client.rows     # while online: the board, kept current
    await link.client.grove_do("open", "local", repo="app", folder="quick-Example")
    link.stop(); await task

After each reconnect the link asks again for what was open: the board (grove.watch, unless
watch_board=False), and the pane last given to watch(). While it is away, `client` is None
and asking raises ConnectionLost. A machine that is off is the normal case, not an error.
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable, Optional

from .client import BridgeClient, Connect, Message
from .errors import ConnectionLost, Refused, TooOld

BACKOFF_FIRST, BACKOFF_MAX = 0.5, 15.0  # seconds, doubling while a bridge is away
REFUSED_WAIT = 60.0  # a 401/403: only a change on that machine fixes it
TOO_OLD_WAIT = 300.0


class BridgeLink:
    def __init__(
        self,
        url: str,
        *,
        on_change: Optional[Callable[[], None]] = None,
        on_message: Optional[Callable[[Message], None]] = None,
        connect: Optional[Connect] = None,
        watch_board: bool = True,
        backoff: tuple = (BACKOFF_FIRST, BACKOFF_MAX),
    ):
        self.url = url
        self.on_change = on_change or (lambda: None)
        self.on_message = on_message
        self._connect = connect
        self.watch_board = watch_board
        self.backoff = backoff
        self.client: Optional[BridgeClient] = None
        self.status = "connecting"
        self.error = ""
        #: When the status last changed, and when the bridge was last heard from (time.time()).
        self.since = time.time()
        self.heard = 0.0
        self.watching: Optional[tuple] = None
        self.stopped = False
        # Made in run(): on Python 3.9 an Event binds to the loop current when it is made.
        self._wake: Optional[asyncio.Event] = None

    def _set(self, status: str, error: str = "") -> None:
        if (status, error) != (self.status, self.error):
            self.status, self.error, self.since = status, error, time.time()
            self.on_change()

    async def run(self) -> None:
        """Keeps the bridge connected until stop()."""
        first, top = self.backoff
        wait = first
        self._wake = asyncio.Event()
        while not self.stopped:
            try:
                client = await BridgeClient.open(self.url, connect=self._connect)
            except asyncio.CancelledError:
                raise
            except Refused as e:
                self._set("refused", str(e))
                wait = REFUSED_WAIT
            except TooOld as e:
                self._set("too old", str(e))
                wait = TOO_OLD_WAIT
            except Exception as e:  # noqa: BLE001 - not reached: offline, and tried again
                self._set("offline", "no answer" if isinstance(e, asyncio.TimeoutError) else (getattr(e, "strerror", None) or str(e) or type(e).__name__)[:160])
            else:
                wait = first
                await self._serve(client)
                if not self.stopped:
                    self._set("offline", "the bridge closed the connection")
            if self.stopped:
                return
            self._wake.clear()
            if self.stopped:
                return
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except asyncio.TimeoutError:
                pass
            if wait < REFUSED_WAIT:
                wait = min(wait * 2, top)

    async def _serve(self, client: BridgeClient) -> None:
        self.client = client
        self.heard = time.time()

        def heard(msg: Message) -> None:
            self.heard = time.time()
            if msg.get("t") in ("bridge", "session", "grove"):
                self.on_change()
            if self.on_message:
                self.on_message(msg)

        client.on("*", heard)
        self._set("online")
        try:
            if self.watch_board:
                await client.grove_watch()
            if self.watching:
                await client.watch(*self.watching)
            await client.wait_closed()
        finally:
            self.client = None
            self.on_change()

    def stop(self) -> None:
        self.stopped = True
        if self._wake:
            self._wake.set()
        if self.client is not None:
            asyncio.ensure_future(self.client.close())

    def retry_now(self) -> None:
        """Stops waiting out the backoff (a user asked to reconnect)."""
        if self._wake:
            self._wake.set()

    @property
    def online(self) -> BridgeClient:
        """The connected client, or ConnectionLost saying how the bridge is."""
        if self.client is None or self.client.closed:
            raise ConnectionLost(f"the bridge is {self.status}" + (f" ({self.error})" if self.error else ""))
        return self.client

    async def watch(self, pane: str, cols: Optional[int] = None, rows: Optional[int] = None) -> None:
        """Watches a pane, and watches it again after each reconnect."""
        self.watching = (pane, cols, rows)
        await self.online.watch(pane, cols, rows)

    async def unwatch(self) -> None:
        self.watching = None
        if self.client is not None and not self.client.closed:
            await self.client.unwatch()
