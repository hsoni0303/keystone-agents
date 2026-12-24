"""The model-call queue: a cap on the calls in flight to one model server, lower while that server is busy with other
work; interactive work before background work, and turns by person, so one person's large team can't starve another's
question. It never drops a call and never times one out."""

from __future__ import annotations

import asyncio
import itertools
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from keystone.models.config import Priority

PRIORITY_RANK: dict[Priority, int] = {"interactive": 0, "background": 1}
REMEMBERED = 1000
"""People whose last turn is known, so that whoever waited longest goes first."""


@dataclass(eq=False)
class _Call:
    rank: int
    person: str
    seq: int
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future[None]
    granted: bool = False


class ModelQueue:
    """`capacity` calls at once, or `when_busy` while `busy()` says the server has no room to spare. The next call is
    the most urgent class's, then the person's with the fewest calls in flight, then the person's served longest ago,
    then the first to come. Runs on several event loops may share one queue."""

    def __init__(self, capacity: int = 8, *, when_busy: int | None = None, busy: Callable[[], bool] | None = None,
                 poll_s: float = 2.0) -> None:
        self.capacity = max(1, capacity)
        self.when_busy = max(1, min(when_busy or capacity, self.capacity))
        self.poll_s = poll_s
        self._busy = busy
        self._room_until = 0.0
        """Until when the last look at the server holds that there was room; past it the server counts as busy."""
        self._reading = False
        self.running = 0
        self._waiting: list[_Call] = []
        self._in_flight: dict[str, int] = {}
        self._served: OrderedDict[str, int] = OrderedDict()
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    def resize(self, capacity: int) -> None:
        """Change how many may be in flight at once. Those there is room for now go at once."""
        with self._lock:
            self.capacity = max(1, capacity)
            self._wake()

    def _limit(self) -> int:
        return self.capacity if self._busy is None or time.monotonic() < self._room_until else self.when_busy

    def _wake(self) -> None:
        """Send what may go now. Called with the lock held."""
        while self._waiting and self.running < self._limit():
            call = min(self._waiting, key=lambda c: (c.rank, self._in_flight.get(c.person, 0),
                                                     self._served.get(c.person, 0), c.seq))
            self._waiting.remove(call)
            call.granted = True
            self.running += 1
            self._in_flight[call.person] = self._in_flight.get(call.person, 0) + 1
            self._served[call.person] = next(self._seq)
            self._served.move_to_end(call.person)
            if len(self._served) > REMEMBERED:
                self._served.popitem(last=False)
            call.loop.call_soon_threadsafe(_grant, call.future)

    def _leave(self, call: _Call) -> None:
        with self._lock:
            if call.granted:
                self.running -= 1
                self._in_flight[call.person] -= 1
                if not self._in_flight[call.person]:
                    del self._in_flight[call.person]
            else:
                self._waiting.remove(call)
            self._wake()

    def _look(self) -> None:
        """Ask the server how busy it is (one caller at a time) and send what may go now. Blocks: run in a thread."""
        with self._lock:
            if self._reading or self._busy is None:
                return
            self._reading = True
        room = False
        try:
            room = not self._busy()
        finally:
            with self._lock:
                self._reading = False
                self._room_until = time.monotonic() + 3 * self.poll_s if room else 0.0
                self._wake()

    @asynccontextmanager
    async def slot(self, person: str, priority: Priority = "interactive") -> AsyncIterator[float]:
        """Hold a place for one call; yields the seconds it waited."""
        loop, began = asyncio.get_running_loop(), time.monotonic()
        call = _Call(PRIORITY_RANK[priority], person, next(self._seq), loop, loop.create_future())
        with self._lock:
            self._waiting.append(call)
            self._wake()
        try:
            while not call.granted:
                if self._busy is not None:
                    await asyncio.to_thread(self._look)
                await asyncio.wait([call.future], timeout=self.poll_s if self._busy is not None else None)
            yield time.monotonic() - began
        finally:
            self._leave(call)


def _grant(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)
