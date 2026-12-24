"""How fast people ask: one time for each person, in this process or in Postgres, where all servers see it.

It is the time at which nothing of what they asked counts any more. Each request moves it on by its share of a minute,
and one that would move it further than a minute ahead is one too many. So a person can ask for a whole minute's worth
at once, and after that as fast as it comes back."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Protocol

from keystone.storage.database import Storage

MINUTE = 60.0
MANY = 10_000
"""People remembered in this process before those whose time has passed are let go."""


class PaceStore(Protocol):
    async def ask(self, owner: str, per_minute: int) -> float:
        """Count one request; 0 when it may go on, else the seconds until the next one may, and it doesn't count."""
        ...


class PaceHere:
    def __init__(self) -> None:
        self._free: dict[str, float] = {}

    async def ask(self, owner: str, per_minute: int) -> float:
        now, share = time.monotonic(), MINUTE / per_minute
        if len(self._free) > MANY:
            self._free = {who: free for who, free in self._free.items() if free > now}
        free = max(self._free.get(owner, now), now) + share
        if free > now + MINUTE:
            return free - now - MINUTE
        self._free[owner] = free
        return 0.0


class LastingPace:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def ask(self, owner: str, per_minute: int) -> float:
        share, minute = timedelta(seconds=MINUTE / per_minute), timedelta(seconds=MINUTE)
        if await self.storage.do(
                "INSERT INTO keystone_pace AS p (owner, free_at) VALUES (%(owner)s, now() + %(share)s) "
                "ON CONFLICT (owner) DO UPDATE SET free_at = greatest(p.free_at, now()) + %(share)s "
                "WHERE p.free_at + %(share)s <= now() + %(minute)s",
                {"owner": owner, "share": share, "minute": minute}):
            return 0.0
        row = await self.storage.row(
            "SELECT extract(epoch FROM free_at + %s - now() - %s)::float AS wait FROM keystone_pace WHERE owner = %s",
            (share, minute, owner))
        return max(row["wait"], 0.001) if row else 0.0
