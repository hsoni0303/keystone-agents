"""Tickets to begin a live call, and the calls going, in this process or in Postgres. A ticket is kept as its hash and
works once. When a person has more calls than they may, the oldest ends: each asks from time to time whether it still
goes on (`goes_on`), whichever server it is on."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from keystone.storage.database import Storage
from keystone.storage.shared import as_json

KEPT_AFTER_END = timedelta(hours=1)
"""When a call that nobody ended, since its server is gone, is taken out."""


class CallStore(Protocol):
    async def allow(self, id: str, owner: str, hashed: str, kept: dict[str, Any], seconds: float) -> None:
        """Keep a ticket for so long, with what its call needs to know."""
        ...

    async def begin(self, hashed: str, seconds: float) -> tuple[str, dict[str, Any]] | None:
        """Use a ticket: the call's id and what was kept with it. It goes on for so long unless it says more."""
        ...

    async def goes_on(self, id: str, most: int, seconds: float) -> bool:
        """The call goes on for so long, unless its person began `most` others since."""
        ...

    async def end(self, id: str) -> None: ...


@dataclass
class _Held:
    owner: str
    until: float
    kept: dict[str, Any]


class CallsHere:
    def __init__(self) -> None:
        self._tickets: dict[str, tuple[str, _Held]] = {}
        self._calls: dict[str, _Held] = {}

    async def allow(self, id: str, owner: str, hashed: str, kept: dict[str, Any], seconds: float) -> None:
        now = time.monotonic()
        self._tickets = {h: t for h, t in self._tickets.items() if t[1].until > now}
        self._tickets[hashed] = id, _Held(owner, now + seconds, kept)

    async def begin(self, hashed: str, seconds: float) -> tuple[str, dict[str, Any]] | None:
        id, held = self._tickets.pop(hashed, (None, None))
        now = time.monotonic()
        if id is None or held is None or held.until <= now:
            return None
        self._calls = {i: call for i, call in self._calls.items() if call.until > now}
        self._calls[id] = _Held(held.owner, now + seconds, {})
        return id, held.kept

    async def goes_on(self, id: str, most: int, seconds: float) -> bool:
        call, now = self._calls.get(id), time.monotonic()
        if call is None:
            return False
        theirs = [i for i, other in self._calls.items() if (other.owner == call.owner and other.until > now) or i == id]
        if len(theirs) - theirs.index(id) > most:
            return False
        call.until = now + seconds
        return True

    async def end(self, id: str) -> None:
        self._calls.pop(id, None)


class LastingCalls:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def allow(self, id: str, owner: str, hashed: str, kept: dict[str, Any], seconds: float) -> None:
        await self.storage.do("DELETE FROM keystone_call_ticket WHERE until < now()", ())
        await self.storage.do("INSERT INTO keystone_call_ticket (id, owner, hashed, kept, until) "
                              "VALUES (%s, %s, %s, %s, now() + %s)",
                              (id, owner, hashed, as_json(kept), timedelta(seconds=seconds)))

    async def begin(self, hashed: str, seconds: float) -> tuple[str, dict[str, Any]] | None:
        row = await self.storage.row(
            "WITH used AS ("
            "DELETE FROM keystone_call_ticket WHERE hashed = %s AND until > now() RETURNING id, owner, kept), "
            "begun AS (INSERT INTO keystone_call (id, owner, until) SELECT id, owner, now() + %s FROM used) "
            "SELECT id, kept FROM used", (hashed, timedelta(seconds=seconds)))
        return (row["id"], dict(row["kept"])) if row else None

    async def goes_on(self, id: str, most: int, seconds: float) -> bool:
        return bool(await self.storage.do(
            "UPDATE keystone_call AS mine SET until = now() + %s WHERE id = %s AND %s > ("
            "SELECT count(*) FROM keystone_call AS other WHERE other.owner = mine.owner "
            "AND other.nr > mine.nr AND other.until > now())", (timedelta(seconds=seconds), id, most)))

    async def end(self, id: str) -> None:
        await self.storage.do("DELETE FROM keystone_call WHERE id = %s OR until < now() - %s", (id, KEPT_AFTER_END))
