"""What is to be done for people at a time, once over all servers. Whoever takes one has it for a while; when they are
gone before they said what comes next, it is there to be taken again."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from pydantic import Field

from keystone.core.principal import Owned
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import one_at_a_time


class Due(Owned):
    what: str
    """What kind of work it is: who does it goes by this name."""
    at: datetime | None = None
    """When; None: it waits for something else to happen."""
    taken_until: datetime | None = None
    """A server works on it until then."""
    person: dict[str, Any]
    """Who it is for, without their token (`kept_person`)."""
    data: dict[str, Any] = Field(default_factory=dict)

    @property
    def ready_at(self) -> datetime | None:
        return max(self.at, self.taken_until) if self.at and self.taken_until else self.at


DueRule = Callable[[Due | None], Due | None]


class DueStore(Protocol):
    async def get(self, owner: str, id: str) -> Due | None: ...

    async def put(self, owner: str, id: str, rule: DueRule) -> Due | None:
        """Make one, change it or take it away: the rule is given it as it stands (None: there is none), while nobody
        else can change it, and gives what there is from now on."""
        ...

    async def take(self, what: str, now: datetime, until: datetime, *, most: int) -> list[Due]:
        """Those whose time has come, the longest due first, for the caller alone until then."""
        ...


class DuesHere(OwnedHere[Due]):
    """Kept in this process."""

    async def put(self, owner: str, id: str, rule: DueRule) -> Due | None:
        after = rule(await self.get(owner, id))
        if after is None:
            self._kept.pop(id, None)
        else:
            self._kept[id] = after
        return after

    async def take(self, what: str, now: datetime, until: datetime, *, most: int) -> list[Due]:
        ready = sorted((r, d.id) for d in self._kept.values() if d.what == what and (r := d.ready_at) and r <= now)
        taken = [self._kept[id].model_copy(update={"taken_until": until}) for _, id in ready[:most]]
        self._kept |= {d.id: d for d in taken}
        return taken


class LastingDues(LastingOwned[Due]):
    record, table = Due, "keystone_due"
    columns = ("what", "ready_at")

    async def put(self, owner: str, id: str, rule: DueRule) -> Due | None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, self.table, id)
            there = await self._held(conn, owner, id)
            after = rule(there)
            if after is not None:
                await (self._write if there is not None else self._add)(conn, after)
            elif there is not None:
                await conn.execute("DELETE FROM keystone_due WHERE id = %s", (id,))
        return after

    async def take(self, what: str, now: datetime, until: datetime, *, most: int) -> list[Due]:
        async with self.storage.connection() as conn, conn.transaction():
            rows = await (await conn.execute(
                "SELECT body FROM keystone_due WHERE what = %s AND ready_at <= %s ORDER BY ready_at, id LIMIT %s "
                "FOR UPDATE SKIP LOCKED", (what, now, most))).fetchall()
            taken = [Due.model_validate(row["body"]).model_copy(update={"taken_until": until}) for row in rows]
            for due in taken:
                await self._write(conn, due)
        return taken
