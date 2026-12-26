"""The model-call queue: a cap on the calls in flight to one model server, lower while that server is busy with other
work; interactive work before background work, and turns by person, so one person's large team can't starve another's
question. It never drops a call and never times one out."""

from __future__ import annotations

import asyncio
import itertools
import math
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from keystone.models.config import Priority

PRIORITY_RANK: dict[Priority, int] = {"talking": 0, "interactive": 1, "thread": 2, "background": 3}
TALKS_S = 20.0
"""Somebody who asked aloud still talks for so long after the last call for them."""
RISES_AFTER_S = 30.0
"""A call that waits goes up a class each time so long is over, so that none waits for ever."""
REMEMBERED = 1000
"""People whose last turn is known, so that whoever waited longest goes first."""


@dataclass(eq=False)
class _Call:
    rank: int
    person: str
    seq: int
    since: float
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future[None]
    granted: bool = False

    @property
    def whose(self) -> tuple[int, str]:
        """A person's calls count within their class: the threads an agent opened take no turn from what they ask."""
        return self.rank, self.person

    def class_now(self, now: float) -> int:
        """Nobody comes before those who talk by having waited."""
        return max(min(self.rank, 1), self.rank - int((now - self.since) / RISES_AFTER_S))


class ModelQueue:
    """`capacity` calls at once, or `when_busy` while `busy()` says the server has no room to spare. The next call is
    the most urgent class's (what a person asks aloud, what they write, a thread an agent opened, background work),
    then the person's with the fewest calls of that class in flight, then the person's served longest ago, then the
    first to come. Runs on several event loops may share one queue. `beside_talk`: how many of the other classes go at
    once while somebody talks."""

    def __init__(self, capacity: int = 8, *, when_busy: int | None = None, busy: Callable[[], bool] | None = None,
                 poll_s: float = 2.0, beside_talk: int | None = None) -> None:
        self.capacity = max(1, capacity)
        self.when_busy = max(1, min(when_busy or capacity, self.capacity))
        self.poll_s = poll_s
        self.beside_talk = beside_talk
        self._talks_until = 0.0
        self._busy = busy
        self._room_until = 0.0
        """Until when the last look at the server holds that there was room; past it the server counts as busy."""
        self._reading = False
        self.running = 0
        self._waiting: list[_Call] = []
        self._in_flight: dict[tuple[int, str], int] = {}
        self._served: OrderedDict[tuple[int, str], int] = OrderedDict()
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
            now = time.monotonic()
            if not (may_go := self._may_go(now)):
                return
            call = min(may_go, key=lambda c: (c.class_now(now), self._in_flight.get(c.whose, 0),
                                                     self._served.get(c.whose, 0), c.seq))
            self._waiting.remove(call)
            call.granted = True
            self.running += 1
            self._in_flight[call.whose] = self._in_flight.get(call.whose, 0) + 1
            self._served[call.whose] = next(self._seq)
            self._served.move_to_end(call.whose)
            if len(self._served) > REMEMBERED:
                self._served.popitem(last=False)
            call.loop.call_soon_threadsafe(_grant, call.future)

    def _may_go(self, now: float) -> list[_Call]:
        """Those that wait, without what has to stay behind while somebody talks. One of these is always at work then,
        and its end is when the next may go."""
        others = sum(n for (rank, _), n in self._in_flight.items() if rank > 0)
        if self.beside_talk is None or now >= self._talks_until or others < self.beside_talk:
            return self._waiting
        return [c for c in self._waiting if c.rank == 0]

    def _leave(self, call: _Call) -> None:
        with self._lock:
            if call.rank == 0:
                self._talks_until = time.monotonic() + TALKS_S
            if call.granted:
                self.running -= 1
                self._in_flight[call.whose] -= 1
                if not self._in_flight[call.whose]:
                    del self._in_flight[call.whose]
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
        call = _Call(PRIORITY_RANK[priority], person, next(self._seq), began, loop, loop.create_future())
        with self._lock:
            if call.rank == 0:
                self._talks_until = math.inf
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
