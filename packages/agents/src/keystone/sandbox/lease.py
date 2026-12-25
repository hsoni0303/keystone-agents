"""A task's right to one sandbox at a time: another takes the place of one that fails."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from keystone.sandbox.harness import Harness, SandboxGoneError
from keystone.sandbox.places import Place

if TYPE_CHECKING:
    from keystone.sandbox.pool import Held, Sandboxes

ROOM_S = 0.05
"""How often a task that has its turn, but no room yet, looks again."""


class Lease:
    def __init__(self, pool: Sandboxes) -> None:
        self.pool = pool
        self._held: Held | None = None
        self._taking: asyncio.Future[Held | None] | None = None

    @property
    def harness(self) -> Harness:
        assert self._held is not None
        assert self._held.harness is not None
        return self._held.harness

    async def take(self, avoid: Place | None = None) -> None:
        while self._held is None:
            self._taking = asyncio.ensure_future(asyncio.to_thread(self.pool.take, avoid))
            self._held = await asyncio.shield(self._taking)
            self._taking = None
            if self._held is None:
                await asyncio.sleep(ROOM_S)

    async def another(self, gone: SandboxGoneError) -> Harness:
        failed, self._held = self._held, None
        if failed is not None:
            await asyncio.to_thread(self.pool.failed, failed, gone)
        await self.take(failed.place if failed is not None and gone.cause == "stopped" else None)
        return self.harness

    async def end(self) -> None:
        if self._taking is not None:  # stopped while one was being started, which must not be left behind
            await asyncio.wait([self._taking])
            self._held = None if self._taking.exception() else self._taking.result()
        if self._held is not None:
            held, self._held = self._held, None
            await asyncio.to_thread(self.pool.give_back, held, now=True)
