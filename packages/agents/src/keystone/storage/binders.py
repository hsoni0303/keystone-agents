"""Binders: what a person keeps together for their chats, and which chat is in which."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from pydantic import Field

from keystone.core.principal import Owned
from keystone.core.results import utcnow
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, newest, one_at_a_time, paged


class Binder(Owned):
    name: str
    about: str = ""
    instructions: str = ""
    """How the person wants to be answered in its chats, in their own words."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


@dataclass(frozen=True)
class Filed:
    """A chat (its stored thread) in a binder."""

    thread: str
    binder: str
    at: datetime = field(default_factory=utcnow)


class BinderStore(Protocol):
    async def keep(self, record: Binder, *, most: int) -> bool:
        """Keep a new one; False when the person has `most` already."""
        ...

    async def named(self, record: Binder, *, most: int) -> Binder | None:
        """The person's binder of that name, or this new one, kept; None when they have `most` already. Two that ask at
        once are given the same."""
        ...

    async def get(self, owner: str, id: str) -> Binder | None: ...

    async def all(self, owner: str) -> list[Binder]:
        """The person's, by name."""
        ...

    async def change(self, owner: str, id: str, rule: Callable[[Binder], Binder]) -> Binder | None: ...

    async def delete(self, owner: str, id: str) -> Binder | None:
        """Its chats are in none from then on."""
        ...

    async def put(self, thread: str, binder: str | None) -> None:
        """A chat is in this binder from now on, or in none."""
        ...

    async def of(self, thread: str) -> Binder | None:
        """The one a chat is in."""
        ...

    async def chats(self, binder: str, *, limit: int = PAGE, after: Place | None = None) -> list[Filed]:
        """What is in it, the last put there first."""
        ...


def _named(binder: Binder) -> tuple[str, str]:
    return binder.name.casefold(), binder.id


def _of_name(binders: list[Binder], name: str) -> Binder | None:
    return next((b for b in binders if b.name.casefold() == name.casefold()), None)


class BindersHere(OwnedHere[Binder]):
    """Binders kept in this process."""

    def __init__(self) -> None:
        super().__init__()
        self._filed: dict[str, Filed] = {}

    async def all(self, owner: str) -> list[Binder]:
        return sorted(self._of(owner), key=_named)

    async def named(self, record: Binder, *, most: int) -> Binder | None:
        if there := _of_name(self._of(record.owner), record.name):
            return there
        return record if await self.keep(record, most=most) else None

    async def delete(self, owner: str, id: str) -> Binder | None:
        gone = await super().delete(owner, id)
        if gone is not None:
            self._filed = {k: f for k, f in self._filed.items() if f.binder != id}
        return gone

    async def put(self, thread: str, binder: str | None) -> None:
        self._filed.pop(thread, None)
        if binder is not None:
            self._filed[thread] = Filed(thread, binder)

    async def of(self, thread: str) -> Binder | None:
        found = self._filed.get(thread)
        return self._kept.get(found.binder) if found is not None else None

    async def chats(self, binder: str, *, limit: int = PAGE, after: Place | None = None) -> list[Filed]:
        return paged((f for f in self._filed.values() if f.binder == binder), lambda f: (f.at, f.thread), limit, after)


class LastingBinders(LastingOwned[Binder]):
    record, table = Binder, "keystone_binder"

    async def all(self, owner: str) -> list[Binder]:
        return sorted(await self._all("owner = %s", (owner,)), key=_named)

    async def named(self, record: Binder, *, most: int) -> Binder | None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, self.table, record.owner)
            rows = await (await conn.execute("SELECT body FROM keystone_binder WHERE owner = %s",
                                             (record.owner,))).fetchall()
            if there := _of_name([Binder.model_validate(row["body"]) for row in rows], record.name):
                return there
            return record if await self._kept(conn, record, most) else None

    async def put(self, thread: str, binder: str | None) -> None:
        if binder is None:
            await self.storage.do("DELETE FROM keystone_filed WHERE thread = %s", (thread,))
            return
        await self.storage.do("INSERT INTO keystone_filed (thread, binder, at) VALUES (%s, %s, now()) "
                              "ON CONFLICT (thread) DO UPDATE SET binder = EXCLUDED.binder, at = now()",
                              (thread, binder))

    async def of(self, thread: str) -> Binder | None:
        return await self._one("id = (SELECT binder FROM keystone_filed WHERE thread = %s)", (thread,))

    async def chats(self, binder: str, *, limit: int = PAGE, after: Place | None = None) -> list[Filed]:
        page, place = newest("at", limit, after, id="thread")
        query = "SELECT thread, binder, at FROM keystone_filed WHERE binder = %s" + page  # noqa: S608 - fixed text
        return [Filed(**row) for row in await self.storage.rows(query, (binder, *place))]
