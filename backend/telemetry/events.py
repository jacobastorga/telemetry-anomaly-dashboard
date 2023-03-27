"""Fan-out of scoring events to server-sent event clients."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator


class Broadcaster:
    def __init__(self, capacity: int = 500):
        self.capacity = capacity
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queues: set[asyncio.Queue[str]] = set()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, kind: str, data: dict) -> None:
        """Safe to call from the scoring thread."""
        if self._loop is None or self._loop.is_closed():
            return
        message = f"event: {kind}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
        self._loop.call_soon_threadsafe(self._deliver, message)

    def _deliver(self, message: str) -> None:
        for queue in self._queues:
            if queue.full():
                # A client that cannot keep up loses its oldest events. It gets
                # the full history again from the REST endpoint on reconnect.
                queue.get_nowait()
            queue.put_nowait(message)

    async def stream(self, heartbeat: float = 15.0) -> AsyncIterator[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(self.capacity)
        self._queues.add(queue)
        try:
            yield "retry: 2000\n\n"
            while True:
                try:
                    yield await asyncio.wait_for(queue.get(), heartbeat)
                except TimeoutError:
                    # Comment line. Keeps proxies from closing an idle stream.
                    yield ": ping\n\n"
        finally:
            self._queues.discard(queue)

    @property
    def clients(self) -> int:
        return len(self._queues)
