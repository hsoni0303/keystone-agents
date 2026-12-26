"""What the stores of people's own things have in common: nobody is given what is another's, and a change is a rule
applied to the record as it stands."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from keystone.core.principal import Owned
from keystone.storage.database import Storage, counted
from keystone.storage.shared import Place, as_json, newest, one_at_a_time


class OwnedHere[T: Owned]:
    """Kept in this process."""

    def __init__(self) -> None:
        self._kept: dict[str, T] = {}

    def _of(self, owner: str) -> list[T]:
        return [one for one in self._kept.values() if one.owner == owner]

    async def keep(self, record: T, *, most: int) -> bool:
        """Keep a new one; False when its person has `most` already."""
        if len(self._of(record.owner)) >= most:
            return False
        self._kept[record.id] = record
        return True

    async def delete(self, owner: str, id: str) -> T | None:
        """The one that is gone now; None when there was none."""
        return self._kept.pop(id) if await self.get(owner, id) else None

    async def get(self, owner: str, id: str) -> T | None:
        found = self._kept.get(id)
        return found if found is not None and found.owner == owner else None

    async def change(self, owner: str, id: str, rule: Callable[[T], T]) -> T | None:
        found = await self.get(owner, id)
        if found is None:
            return None
        self._kept[id] = rule(found)
        return self._kept[id]


# ruff: noqa: S608 - the only text put into these queries is a store's own: its table, its columns, its conditions


class LastingOwned[T: Owned]:
    """Kept in a table that has `id`, `owner`, the whole record as `body`, and the fields it is looked for by
    (`columns`)."""

    record: type[T]
    table: str
    columns: tuple[str, ...] = ()
    listed: str = "body"
    """What a page of them reads: less than the whole record where that is long."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def _row(self, record: T) -> dict[str, Any]:
        return {"body": as_json(record), **{name: getattr(record, name) for name in self.columns}}

    async def keep(self, record: T, *, most: int) -> bool:
        """Keep a new one; False when its person has `most` already."""
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, self.table, record.owner)
            return await self._kept(conn, record, most)

    async def _kept(self, conn: Any, record: T, most: int) -> bool:
        """The same, while nobody else adds one for this person."""
        if await counted(conn, f"{self.table} WHERE owner = %s", (record.owner,)) >= most:
            return False
        await self._add(conn, record)
        return True

    async def delete(self, owner: str, id: str) -> T | None:
        """The one that is gone now; None when there was none."""
        return await self.storage.record(
            self.record, f"DELETE FROM {self.table} WHERE owner = %s AND id = %s RETURNING body", (owner, id))

    async def get(self, owner: str, id: str) -> T | None:
        return await self._one("owner = %s AND id = %s", (owner, id))

    async def change(self, owner: str, id: str, rule: Callable[[T], T]) -> T | None:
        async with self.storage.connection() as conn, conn.transaction():
            return await self._change(conn, owner, id, rule)

    async def _change(self, conn: Any, owner: str, id: str, rule: Callable[[T], T]) -> T | None:
        found = await self._held(conn, owner, id)
        if found is None:
            return None
        after = rule(found)
        await self._write(conn, after)
        return after

    async def _held(self, conn: Any, owner: str, id: str) -> T | None:
        """The record, which nobody else can change until the transaction ends."""
        row = await (await conn.execute(f"SELECT body FROM {self.table} WHERE owner = %s AND id = %s FOR UPDATE",
                                        (owner, id))).fetchone()
        return self.record.model_validate(row["body"]) if row else None

    async def _add(self, conn: Any, record: T, *, if_there: str = "") -> bool:
        """Whether it was written. `if_there`: what happens when there is one of that id; an error if not said."""
        row = {"id": record.id, "owner": record.owner, **self._row(record)}
        done = await conn.execute(f"INSERT INTO {self.table} ({', '.join(row)}) "
                                  f"VALUES ({', '.join(['%s'] * len(row))}) {if_there}", tuple(row.values()))
        return bool(done.rowcount)

    async def _write(self, conn: Any, record: T) -> None:
        row = self._row(record)
        await conn.execute(f"UPDATE {self.table} SET {', '.join(f'{name} = %s' for name in row)} WHERE id = %s",
                           (*row.values(), record.id))

    async def _all(self, where: str, values: tuple[Any, ...], *, what: str = "body") -> list[T]:
        return await self.storage.records(self.record, f"SELECT {what} FROM {self.table} WHERE {where}", values)

    async def _one(self, where: str, values: tuple[Any, ...]) -> T | None:
        return next(iter(await self._all(where, values)), None)

    async def _page(self, where: str, values: tuple[Any, ...], by: str, limit: int, after: Place | None) -> list[T]:
        """The newest by that column first, from `after` on."""
        page, place = newest(by, limit, after)
        return await self._all(where + page, (*values, *place), what=self.listed)
