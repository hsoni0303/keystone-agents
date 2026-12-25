"""Work done beside what called for it: the caller goes on, and whoever owns the work can wait for it or end it."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

log = logging.getLogger("keystone")

POLL_S = 0.1
"""How often what waits for another part of a run looks whether that is there."""


async def every(seconds: float, work: Callable[[], Awaitable[object]], failed: str) -> None:
    """Do this now and again after so long, for as long as the task that waits for it. What goes wrong is logged as
    `failed`, and the next time tries again."""
    while True:
        try:
            await work()
        except Exception:
            log.exception(failed)
        await asyncio.sleep(seconds)


class Background:
    """Tasks under way, each kept until it ends: asyncio itself holds on to none."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def __bool__(self) -> bool:
        return bool(self._tasks)

    def start[T](self, work: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def settled(self, within: float | None = None) -> bool:
        """Wait until all has ended, and what was started meanwhile too. False: after `within` seconds some goes on.

        It waits with `asyncio.wait` and not `gather`: a task is done a moment before it is taken from the set, and
        `gather` on such tasks comes back without letting that happen, so the loop would never end."""
        until = None if within is None else time.monotonic() + within
        while self._tasks:
            left = None if until is None else until - time.monotonic()
            if left is not None and left <= 0:
                return False
            await asyncio.wait(self._tasks, timeout=left)
        return True

    async def cancel(self) -> None:
        """End what is under way, and wait until it has ended."""
        for task in self._tasks:
            task.cancel()
        await self.settled()
