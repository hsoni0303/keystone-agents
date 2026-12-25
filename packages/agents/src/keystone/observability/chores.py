"""What is done now and then beside the runs: grading, sending scores on, and deleting what is old."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

log = logging.getLogger("keystone.observability")
DAILY = 24 * 60 * 60.0


@dataclass(frozen=True)
class Chore:
    what: str
    every: float
    """Seconds between one time and the next."""
    do: Callable[[], Awaitable[object]]

    async def watch(self) -> None:
        """Do it now and again until cancelled. One that fails is done again next time."""
        while True:
            try:
                await self.do()
            except Exception as exc:
                log.warning("%s failed (%s: %s): tried again later", self.what, type(exc).__name__, exc)
            await asyncio.sleep(self.every)
