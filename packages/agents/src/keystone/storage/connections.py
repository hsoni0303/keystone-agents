"""Where people's connections are kept, in this process or in Postgres. What opens an account is sealed before it gets
here. A connection is changed only while it is held (`held`), by one server at a time."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from typing import Protocol

from keystone.core.connectors import Connection, SignIn
from keystone.core.results import utcnow
from keystone.core.turns import Turns
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import as_json, one_at_a_time

Placing = Callable[[list[Connection]], Connection]
"""Decides from the connections a person has what the new or changed one is."""


class Held:
    """A connection while nobody else can change it."""

    def __init__(self, connection: Connection | None) -> None:
        self.connection = connection
        self.changed = False

    def put(self, connection: Connection) -> None:
        self.connection = connection
        self.changed = True


class ConnectionStore(Protocol):
    async def place(self, owner: str, placing: Placing) -> Connection:
        """Add or change one, with nobody else adding to that person's meanwhile."""
        ...

    async def all(self, owner: str) -> list[Connection]: ...

    async def get(self, owner: str, id: str) -> Connection | None: ...

    def held(self, owner: str, id: str) -> AbstractAsyncContextManager[Held]:
        """Hold one, on every server; what was put is kept at the end, unless it raised."""
        ...

    async def delete(self, owner: str, id: str) -> Connection | None: ...

    async def everyones(self) -> list[tuple[str, str]]:
        """The owner and id of every connection there is."""
        ...

    async def begin(self, sign_in: SignIn) -> None: ...

    async def finish(self, owner: str, key: str) -> SignIn | None:
        """Take a sign-in that hasn't run out, once, for the person who began it."""
        ...


def _order(connection: Connection) -> tuple[datetime, str]:
    return connection.created_at, connection.id


class ConnectionsHere(OwnedHere[Connection]):
    """Connections kept in this process."""

    def __init__(self) -> None:
        super().__init__()
        self._sign_ins: dict[str, SignIn] = {}
        self._turns = Turns()

    async def place(self, owner: str, placing: Placing) -> Connection:
        made = placing(await self.all(owner))
        async with self._turns.of(made.id):
            self._kept[made.id] = made
        return made

    async def all(self, owner: str) -> list[Connection]:
        return sorted(self._of(owner), key=_order)

    @asynccontextmanager
    async def held(self, owner: str, id: str) -> AsyncIterator[Held]:
        async with self._turns.of(id):
            held = Held(await self.get(owner, id))
            yield held
            if held.changed and held.connection is not None:
                self._kept[id] = held.connection

    async def delete(self, owner: str, id: str) -> Connection | None:
        async with self._turns.of(id):
            return await super().delete(owner, id)

    async def everyones(self) -> list[tuple[str, str]]:
        return [(c.owner, c.id) for c in self._kept.values()]

    async def begin(self, sign_in: SignIn) -> None:
        self._sign_ins = {k: s for k, s in self._sign_ins.items() if s.expires_at > utcnow()} | {sign_in.key: sign_in}

    async def finish(self, owner: str, key: str) -> SignIn | None:
        found = self._sign_ins.get(key)
        if found is None or found.owner != owner:
            return None
        del self._sign_ins[key]
        return found if found.expires_at > utcnow() else None


class LastingConnections(LastingOwned[Connection]):
    record, table = Connection, "keystone_connection"

    async def place(self, owner: str, placing: Placing) -> Connection:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_connection", owner)
            rows = await (await conn.execute("SELECT body FROM keystone_connection WHERE owner = %s FOR UPDATE",
                                             (owner,))).fetchall()
            made = placing(sorted((Connection.model_validate(row["body"]) for row in rows), key=_order))
            await self._add(conn, made, if_there="ON CONFLICT (id) DO UPDATE SET body = EXCLUDED.body")
        return made

    async def all(self, owner: str) -> list[Connection]:
        return sorted(await self._all("owner = %s", (owner,)), key=_order)

    @asynccontextmanager
    async def held(self, owner: str, id: str) -> AsyncIterator[Held]:
        async with self.storage.connection() as conn, conn.transaction():
            held = Held(await self._held(conn, owner, id))
            yield held
            if held.changed and held.connection is not None:
                await self._write(conn, held.connection)

    async def everyones(self) -> list[tuple[str, str]]:
        rows = await self.storage.rows("SELECT owner, id FROM keystone_connection ORDER BY id")
        return [(row["owner"], row["id"]) for row in rows]

    async def begin(self, sign_in: SignIn) -> None:
        await self.storage.do("DELETE FROM keystone_sign_in WHERE expires_at < now()")
        await self.storage.do("INSERT INTO keystone_sign_in (key, owner, expires_at, body) VALUES (%s, %s, %s, %s)",
                              (sign_in.key, sign_in.owner, sign_in.expires_at, as_json(sign_in)))

    async def finish(self, owner: str, key: str) -> SignIn | None:
        found = await self.storage.record(
            SignIn, "DELETE FROM keystone_sign_in WHERE owner = %s AND key = %s RETURNING body", (owner, key))
        return found if found is not None and found.expires_at > utcnow() else None
