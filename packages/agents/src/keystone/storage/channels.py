"""Channels: a person's topics, and which of their chats stand in which. A chat that was opened by an agent, or that
stands in a channel, has a note here; every other chat has none."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from keystone.core.results import utcnow
from keystone.storage.database import Storage, storable
from keystone.storage.shared import PAGE, Place, as_json, newest, one_at_a_time, paged


@dataclass(frozen=True)
class Channel:
    id: str
    owner: str
    name: str
    about: str = ""
    by_agent: bool = False
    archived: bool = False
    created_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True)
class Placed:
    """A chat and its place."""

    thread: str
    owner: str
    channel: str | None = None
    by_agent: bool = False
    """An agent opened it."""
    asked_in: str | None = None
    """The chat it was opened from (its stored thread)."""
    run_id: str | None = None
    """The run that opened it."""
    said: tuple[str, ...] = ()
    """What the person had said when it was opened, and the addresses it was given: what it may use as theirs."""
    depth: str | None = None
    """How deep its agent was asked to work (`depth:`)."""
    chat: tuple[str, ...] = ()
    """The last messages of the chat it was opened from, where it was given them."""
    after: tuple[str, ...] = ()
    """The chats whose results its work needs: it begins once they have ended."""
    created_at: datetime = field(default_factory=utcnow)


class ChannelStore(Protocol):
    async def add(self, channel: Channel, *, most: int) -> Channel | None:
        """Keep a new one. The person's open one of that name, if there is one; None when they have `most` already."""
        ...

    async def get(self, owner: str, id: str) -> Channel | None: ...

    async def all(self, owner: str) -> list[Channel]:
        """The person's, by name."""
        ...

    async def change(self, owner: str, id: str, **changes: Any) -> Channel | None:
        """Set its `name`, `about` or `archived`; None when there is none, or another open one has the name."""
        ...

    async def delete(self, owner: str, id: str) -> bool:
        """Its chats stay, in no channel."""
        ...

    async def open(self, placed: Placed) -> bool:
        """Note a chat that an agent opens; False when that is done already."""
        ...

    async def put(self, thread: str, owner: str, channel: str | None) -> None:
        """Place a chat in a channel, or in none."""
        ...

    async def placed(self, thread: str) -> Placed | None: ...

    async def chats(self, owner: str, *, channel: str | None = None, asked_in: str | None = None,
                    by_agent: bool | None = None, limit: int = PAGE, after: Place | None = None) -> list[Placed]:
        """Those in a channel, those opened from a chat, or all that agents opened, the newest first."""
        ...

    async def opened_by(self, run_id: str) -> int:
        """How many a run has opened."""
        ...

    async def said(self, thread: str, *words: str) -> None:
        """The person said more that the chat an agent opened may use as theirs."""
        ...

    async def forget(self, thread: str) -> None:
        """The chat is deleted, and with it what was said there: the chats opened from it stay, without those words."""
        ...


def _same(one: str, other: str) -> bool:
    return one.casefold() == other.casefold()


class ChannelsHere:
    """Channels kept in this process."""

    def __init__(self) -> None:
        self._channels: dict[str, Channel] = {}
        self._placed: dict[str, Placed] = {}

    def _open(self, owner: str) -> list[Channel]:
        return [c for c in self._channels.values() if c.owner == owner and not c.archived]

    async def add(self, channel: Channel, *, most: int) -> Channel | None:
        there = self._open(channel.owner)
        if found := next((c for c in there if _same(c.name, channel.name)), None):
            return found
        if len(there) >= most:
            return None
        self._channels[channel.id] = channel
        return channel

    async def get(self, owner: str, id: str) -> Channel | None:
        found = self._channels.get(id)
        return found if found is not None and found.owner == owner else None

    async def all(self, owner: str) -> list[Channel]:
        return sorted((c for c in self._channels.values() if c.owner == owner), key=lambda c: (c.name.casefold(), c.id))

    async def change(self, owner: str, id: str, **changes: Any) -> Channel | None:
        found = await self.get(owner, id)
        if found is None:
            return None
        changed = replace(found, **changes)
        if not changed.archived and any(_same(c.name, changed.name) for c in self._open(owner) if c.id != id):
            return None
        self._channels[id] = changed
        return changed

    async def delete(self, owner: str, id: str) -> bool:
        if await self.get(owner, id) is None:
            return False
        del self._channels[id]
        self._placed = {k: replace(p, channel=None) if p.channel == id else p for k, p in self._placed.items()}
        return True

    async def open(self, placed: Placed) -> bool:
        return self._placed.setdefault(placed.thread, placed) is placed

    async def put(self, thread: str, owner: str, channel: str | None) -> None:
        self._placed[thread] = replace(self._placed.get(thread, Placed(thread, owner)), channel=channel)

    async def placed(self, thread: str) -> Placed | None:
        return self._placed.get(thread)

    async def chats(self, owner: str, *, channel: str | None = None, asked_in: str | None = None,
                    by_agent: bool | None = None, limit: int = PAGE, after: Place | None = None) -> list[Placed]:
        return paged((p for p in self._placed.values() if p.owner == owner
                      and (channel is None or p.channel == channel) and (asked_in is None or p.asked_in == asked_in)
                      and (by_agent is None or p.by_agent == by_agent)),
                     lambda p: (p.created_at, p.thread), limit, after)

    async def opened_by(self, run_id: str) -> int:
        return sum(p.run_id == run_id for p in self._placed.values())

    async def said(self, thread: str, *words: str) -> None:
        if (found := self._placed.get(thread)) is not None:
            self._placed[thread] = replace(found, said=(*found.said, *words))

    async def forget(self, thread: str) -> None:
        self._placed.pop(thread, None)
        self._placed = {k: replace(p, asked_in=None, said=(), chat=()) if p.asked_in == thread else p
                        for k, p in self._placed.items()}


CHANNEL = "id, owner, name, about, by_agent, archived, created_at"
PLACED = "thread, owner, channel, by_agent, asked_in, run_id, said, depth, chat, after, created_at"
SETTABLE = ("name", "about", "archived")
# ruff: noqa: S608 - the only text put into these queries is CHANNEL, PLACED, SETTABLE and fixed conditions


class LastingChannels:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def add(self, channel: Channel, *, most: int) -> Channel | None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_channel", channel.owner)
            there = await (await conn.execute(f"SELECT {CHANNEL} FROM keystone_channel WHERE owner = %s "
                                              "AND NOT archived", (channel.owner,))).fetchall()
            if found := next((c for c in there if _same(c["name"], storable(channel.name))), None):
                return Channel(**found)
            if len(there) >= most:
                return None
            await conn.execute(f"INSERT INTO keystone_channel ({CHANNEL}) VALUES (%s, %s, %s, %s, %s, %s, %s)", (
                channel.id, channel.owner, channel.name, channel.about, channel.by_agent, channel.archived,
                channel.created_at))
        return channel

    async def get(self, owner: str, id: str) -> Channel | None:
        row = await self.storage.row(f"SELECT {CHANNEL} FROM keystone_channel WHERE owner = %s AND id = %s",
                                     (owner, id))
        return Channel(**row) if row else None

    async def all(self, owner: str) -> list[Channel]:
        return [Channel(**row) for row in await self.storage.rows(
            f"SELECT {CHANNEL} FROM keystone_channel WHERE owner = %s ORDER BY lower(name), id", (owner,))]

    async def change(self, owner: str, id: str, **changes: Any) -> Channel | None:
        from psycopg.errors import UniqueViolation

        if not changes:
            return await self.get(owner, id)
        try:
            row = await self.storage.row(
                f"UPDATE keystone_channel SET {', '.join(f'{name} = %s' for name in SETTABLE if name in changes)} "
                f"WHERE owner = %s AND id = %s RETURNING {CHANNEL}",
                (*(changes[name] for name in SETTABLE if name in changes), owner, id))
        except UniqueViolation:
            return None
        return Channel(**row) if row else None

    async def delete(self, owner: str, id: str) -> bool:
        return bool(await self.storage.do("DELETE FROM keystone_channel WHERE owner = %s AND id = %s", (owner, id)))

    async def open(self, placed: Placed) -> bool:
        return bool(await self.storage.do(
            f"INSERT INTO keystone_placed ({PLACED}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (thread) DO NOTHING", (
                placed.thread, placed.owner, placed.channel, placed.by_agent, placed.asked_in, placed.run_id,
                as_json(placed.said), placed.depth, as_json(placed.chat),
                as_json(placed.after), placed.created_at)))

    async def put(self, thread: str, owner: str, channel: str | None) -> None:
        await self.storage.do("INSERT INTO keystone_placed (thread, owner, channel) VALUES (%s, %s, %s) "
                              "ON CONFLICT (thread) DO UPDATE SET channel = EXCLUDED.channel",
                              (thread, owner, channel))

    async def placed(self, thread: str) -> Placed | None:
        row = await self.storage.row(f"SELECT {PLACED} FROM keystone_placed WHERE thread = %s", (thread,))
        return _placed(row) if row else None

    async def chats(self, owner: str, *, channel: str | None = None, asked_in: str | None = None,
                    by_agent: bool | None = None, limit: int = PAGE, after: Place | None = None) -> list[Placed]:
        given = {"owner": owner, "channel": channel, "asked_in": asked_in, "by_agent": by_agent}
        wanted = {name: value for name, value in given.items() if value is not None}
        page, place = newest("created_at", limit, after, id="thread")
        return [_placed(row) for row in await self.storage.rows(
            f"SELECT {PLACED} FROM keystone_placed WHERE {' AND '.join(f'{name} = %s' for name in wanted)}{page}",
            (*wanted.values(), *place))]

    async def opened_by(self, run_id: str) -> int:
        return await self.storage.count("keystone_placed WHERE run_id = %s", (run_id,))

    async def said(self, thread: str, *words: str) -> None:
        await self.storage.do("UPDATE keystone_placed SET said = (said::jsonb || %s::jsonb)::json WHERE thread = %s",
                              (as_json(words), thread))

    async def forget(self, thread: str) -> None:
        async with self.storage.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM keystone_placed WHERE thread = %s", (thread,))
            await conn.execute("UPDATE keystone_placed SET asked_in = NULL, said = '[]', chat = '[]' "
                               "WHERE asked_in = %s", (thread,))


def _placed(row: dict[str, Any]) -> Placed:
    kept: dict[str, Any] = {**row, "said": tuple(row["said"]), "chat": tuple(row["chat"]), "after": tuple(row["after"])}
    return Placed(**kept)
