import asyncio
from collections import deque
from collections.abc import Callable

MAX_PENDING = 32


class Outbox:
    """One client's unsent messages, in the order they were queued.

    A frame still waiting behind a slow connection is replaced by the next one,
    so the picture never lags. Every other message is kept: a lost result or
    session end leaves the client showing something that is no longer true.
    """

    def __init__(self, limit: int = MAX_PENDING) -> None:
        self._pending: deque = deque()
        self._frame_is_last = False
        self._ready = asyncio.Event()
        self._limit = limit

    def put(self, message) -> bool:
        """Queues a message that must arrive. False when the client is too far behind to keep."""
        if len(self._pending) >= self._limit:
            return False
        self._pending.append(message)
        self._frame_is_last = False
        self._ready.set()
        return True

    def put_frame(self, message, merge: Callable | None = None) -> bool:
        """Queues a frame, in place of an unsent one when nothing was queued after it.

        `merge(unsent, message)` returns what to send when one frame replaces another.
        """
        if self._frame_is_last:
            unsent = self._pending.pop()
            if merge is not None:
                message = merge(unsent, message)
        elif len(self._pending) >= self._limit:
            return False
        self._pending.append(message)
        self._frame_is_last = True
        self._ready.set()
        return True

    async def get(self):
        while not self._pending:
            self._ready.clear()
            await self._ready.wait()
        message = self._pending.popleft()
        if not self._pending:
            self._frame_is_last = False
        return message
