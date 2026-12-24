"""What was found to make agents better, until somebody keeps or drops it, in this process or in Postgres."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from keystone.core.results import utcnow
from keystone.storage.database import Storage
from keystone.storage.shared import as_json, one_at_a_time

State = Literal["open", "kept", "dropped", "replaced"]


class Proposed(BaseModel):
    id: str
    agent: str
    found: dict[str, Any]
    """What was tried and measured."""
    state: State = "open"
    """replaced: a later one for the same agent came before anybody decided."""
    version: int | None = None
    """The agent's version with it, once it is kept."""
    made_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None
    decided_by: str | None = None


class ImprovementStore(Protocol):
    async def add(self, proposed: Proposed) -> None:
        """Keep it; one for the same agent that is still open is replaced."""
        ...

    async def get(self, id: str) -> Proposed | None: ...

    async def newest(self, limit: int = 100) -> list[Proposed]: ...

    async def decide(self, id: str, state: State, *, among: Sequence[State], by: str | None = None,
                     version: int | None = None) -> bool:
        """False when it is in none of the states `among`."""
        ...


class ImprovementsHere:
    def __init__(self) -> None:
        self._kept: dict[str, Proposed] = {}

    async def add(self, proposed: Proposed) -> None:
        for one in list(self._kept.values()):
            if one.agent == proposed.agent:
                await self.decide(one.id, "replaced", among=["open"])
        self._kept[proposed.id] = proposed

    async def get(self, id: str) -> Proposed | None:
        return self._kept.get(id)

    async def newest(self, limit: int = 100) -> list[Proposed]:
        return sorted(self._kept.values(), key=lambda p: (p.made_at, p.id), reverse=True)[:limit]

    async def decide(self, id: str, state: State, *, among: Sequence[State], by: str | None = None,
                     version: int | None = None) -> bool:
        found = self._kept.get(id)
        if found is None or found.state not in among:
            return False
        self._kept[id] = found.model_copy(update={"state": state, "decided_by": by, "version": version,
                                                  "decided_at": utcnow()})
        return True


COLUMNS = "id, agent, found, state, version, made_at, decided_at, decided_by"
# ruff: noqa: S608 - the only text put into these queries is the constant above


class LastingImprovements:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def add(self, proposed: Proposed) -> None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_improvement", proposed.agent)
            await conn.execute("UPDATE keystone_improvement SET state = 'replaced', decided_at = now() "
                               "WHERE agent = %s AND state = 'open'", (proposed.agent,))
            await conn.execute("INSERT INTO keystone_improvement (id, agent, state, made_at, found) "
                               "VALUES (%s, %s, %s, %s, %s)",
                               (proposed.id, proposed.agent, proposed.state, proposed.made_at, as_json(proposed.found)))

    async def get(self, id: str) -> Proposed | None:
        return next(iter(await self._all("WHERE id = %s", (id,))), None)

    async def newest(self, limit: int = 100) -> list[Proposed]:
        return await self._all("ORDER BY made_at DESC, id DESC LIMIT %s", (limit,))

    async def decide(self, id: str, state: State, *, among: Sequence[State], by: str | None = None,
                     version: int | None = None) -> bool:
        return bool(await self.storage.do(
            "UPDATE keystone_improvement SET state = %s, decided_by = %s, version = %s, decided_at = now() "
            "WHERE id = %s AND state = ANY(%s)", (state, by, version, id, list(among))))

    async def _all(self, which: str, values: tuple[Any, ...]) -> list[Proposed]:
        return [Proposed(**row) for row in await self.storage.rows(
            f"SELECT {COLUMNS} FROM keystone_improvement {which}", values)]
