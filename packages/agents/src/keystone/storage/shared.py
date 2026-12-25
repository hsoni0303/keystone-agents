"""What the stores have in common: pages, records kept as JSON, one change of a person's list at a time, work that one
server at a time does, and which store of a kind is in use."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel

from keystone.storage.database import Storage

PAGE = 50
"""How many entries a page of a list has where nobody says."""
Place = tuple[datetime, str]
"""Where a page of a list ended: the time the list goes by and the id of its last entry."""


def paged[T](items: Iterable[T], place: Callable[[T], Place], limit: int, after: Place | None) -> list[T]:
    """The newest first, from `after` on."""
    return sorted((i for i in items if after is None or place(i) < after), key=place, reverse=True)[:limit]


def newest(by: str, limit: int, after: Place | None, *, id: str = "id") -> tuple[str, tuple[Any, ...]]:
    """The same for a query: what stands after its conditions, and the values for it. `by`, `id`: the columns."""
    older = f" AND ({by}, {id}) < (%s, %s)" if after else ""
    return f"{older} ORDER BY {by} DESC, {id} DESC LIMIT %s", (*(after or ()), limit)


def as_json(value: Any) -> Any:
    """A record, or plain data, as its column takes it."""
    from psycopg.types.json import Json

    return Json(value.model_dump(mode="json") if isinstance(value, BaseModel) else value)


async def one_at_a_time(conn: Any, what: str, whose: str = "") -> None:
    """Until the transaction ends nobody else gets past here for the same: what is counted or looked for stays so."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", (what, whose))


class Opens(Protocol):
    """What has the project's database: a Keystone."""

    storage: Storage | None

    async def open(self) -> None: ...


class StoreInUse[T]:
    """Call it for the store, open: the one given; else one in the project's database, and one in this process without
    a database."""

    def __init__(self, keystone: Opens, given: T | None, here: Callable[[], T], lasting: Callable[[Storage], T]
                 ) -> None:
        self._keystone = keystone
        self._store = here() if given is None else given
        self._lasting = lasting if given is None else None

    async def __call__(self) -> T:
        await self._keystone.open()
        if self._keystone.storage is not None and self._lasting is not None:
            self._store, self._lasting = self._lasting(self._keystone.storage), None
        return self._store


class WorkedOn:
    """A table of work that one server at a time does. A server says that it is still there (`beat`); the work of one
    that is silent for `lost_after` seconds is for others."""

    def __init__(self, storage: Storage, *, lost_after: float = 30.0) -> None:
        self.storage = storage
        self.lost_after = lost_after
        self.server = uuid.uuid4().hex
