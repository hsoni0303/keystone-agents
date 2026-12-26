"""The chats people have. Each is written under its stored thread (the person's hashed id is part of it), so another
person's chat is simply not there. A deleted chat stays deleted: only that it was is kept, and a late question never
makes it again."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import md5
from typing import Any, Protocol

from keystone.core.finding import has, words_in
from keystone.core.results import utcnow
from keystone.storage.database import Storage
from keystone.storage.shared import Place, as_json, newest, paged

OPENING = 3
"""First questions kept until the chat has a name of its own."""


@dataclass(frozen=True)
class Chat:
    thread: str
    owner: str
    id: str
    """The chat as its person knows it."""
    agent: str
    title: str
    named: bool = False
    """The person or a model gave it its title; until then it is the first question."""
    opening: Sequence[str] = ()
    """The questions it began with, while it has no name."""
    pinned: bool = False
    archived: bool = False
    incognito: bool = False
    """It was asked in as incognito once, and stays so."""
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True)
class Exchange:
    """A question and its answer, as they are searched."""

    id: str
    """The question's id."""
    question: str
    answer: str
    at: datetime

    @property
    def words(self) -> list[str]:
        return words_in(f"{self.question} {self.answer}")


Found = list[tuple[Chat, Exchange | None]]
"""Chats with what was said there; None where only the title has the words."""


def _in_order(chats: Iterable[Chat], titled: set[str], said: dict[str, Exchange], limit: int) -> Found:
    """Those whose title has the words first, then what was said last."""
    found = [(chat, said.get(chat.thread)) for chat in chats]
    return sorted(found, key=lambda f: (f[0].thread in titled, f[1].at if f[1] else f[0].updated_at, f[0].thread),
                  reverse=True)[:limit]


class ChatStore(Protocol):
    async def open(self, chat: Chat, question: str | None) -> Chat | None:
        """The chat, made if it is new, with one more question asked in it; None when it was deleted."""
        ...

    async def get(self, thread: str) -> Chat | None: ...

    async def page(self, owner: str, *, archived: bool, limit: int, after: Place | None = None,
                   without: str | None = None) -> list[Chat]:
        """The person's chats, the one last used first. `after`: the last one's `updated_at` and thread. `without`:
        how the ids begin of those that are left out."""
        ...

    async def change(self, thread: str, **changes: Any) -> Chat | None:
        """Set its `title`, `pinned` or `archived`. A title the person gives stays."""
        ...

    async def name(self, thread: str, title: str) -> bool:
        """The title a model chose; False when the chat has a name by now."""
        ...

    async def delete(self, thread: str) -> bool: ...

    async def deleted(self, thread: str) -> bool:
        """Whether there was such a chat, and it was deleted."""
        ...

    async def say(self, thread: str, said: Sequence[Exchange]) -> None:
        """Keep what was said in it for searching, unless it is kept. Nothing for a chat that is deleted."""
        ...

    async def unsearched(self, owner: str, limit: int) -> list[Chat]:
        """The person's chats, the last used first, of which nothing was kept for searching. None is incognito."""
        ...

    async def search(self, owner: str, wanted: list[str], limit: int) -> Found:
        """The person's chats that have all these words (`keystone.core.finding`) in their title, or in one question
        with its answer. None is incognito."""
        ...


class ChatsHere:
    """Chats kept in this process."""

    def __init__(self) -> None:
        self._chats: dict[str, Chat] = {}
        self._deleted: set[str] = set()
        self._said: dict[str, dict[str, Exchange]] = {}

    async def open(self, chat: Chat, question: str | None) -> Chat | None:
        if chat.thread in self._deleted:
            return None
        found = self._chats.get(chat.thread, chat)
        opening = found.opening
        if question is not None and not found.named and len(opening) < OPENING:
            opening = [*opening, question]
        self._chats[chat.thread] = replace(found, opening=opening, updated_at=utcnow(), archived=False,
                                           incognito=found.incognito or chat.incognito)
        return self._chats[chat.thread]

    async def get(self, thread: str) -> Chat | None:
        return self._chats.get(thread)

    async def page(self, owner: str, *, archived: bool, limit: int, after: Place | None = None,
                   without: str | None = None) -> list[Chat]:
        return paged((c for c in self._chats.values() if c.owner == owner and c.archived == archived
                      and not (without and c.id.startswith(without))),
                     lambda c: (c.updated_at, c.thread), limit, after)

    async def change(self, thread: str, **changes: Any) -> Chat | None:
        if thread not in self._chats:
            return None
        if "title" in changes:
            changes |= {"named": True, "opening": ()}
        self._chats[thread] = replace(self._chats[thread], **changes)
        return self._chats[thread]

    async def name(self, thread: str, title: str) -> bool:
        found = self._chats.get(thread)
        return found is not None and not found.named and await self.change(thread, title=title) is not None

    async def delete(self, thread: str) -> bool:
        if self._chats.pop(thread, None) is None:
            return False
        self._deleted.add(thread)
        self._said.pop(thread, None)
        return True

    async def deleted(self, thread: str) -> bool:
        return thread in self._deleted

    async def say(self, thread: str, said: Sequence[Exchange]) -> None:
        if thread in self._chats:
            new = {one.id: one for one in said}
            self._said[thread] = {id: one for id, one in self._said.get(thread, {}).items()
                                  if not said or one.at < said[0].at} | new

    def _open_ones(self, owner: str) -> list[Chat]:
        return [c for c in self._chats.values() if c.owner == owner and not c.incognito]

    async def unsearched(self, owner: str, limit: int) -> list[Chat]:
        return paged((c for c in self._open_ones(owner) if c.thread not in self._said),
                     lambda c: (c.updated_at, c.thread), limit, None)

    async def search(self, owner: str, wanted: list[str], limit: int) -> Found:
        chats = self._open_ones(owner)
        titled = {c.thread for c in chats if has(words_in(c.title), wanted)}
        said = {c.thread: max(there, key=lambda e: e.at) for c in chats if (
            there := [e for e in self._said.get(c.thread, {}).values() if has(e.words, wanted)])}
        return _in_order((c for c in chats if c.thread in titled | said.keys()), titled, said, limit)


COLUMNS = "thread, owner, id, agent, title, named, opening, pinned, archived, incognito, created_at, updated_at"
SETTABLE = {"title": "title = %s, named = true, opening = '[]'", "pinned": "pinned = %s", "archived": "archived = %s"}
# ruff: noqa: S608 - the only text put into these queries is COLUMNS and SETTABLE


class LastingChats:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def open(self, chat: Chat, question: str | None) -> Chat | None:
        return await self._one(
            "INSERT INTO keystone_chat AS c (thread, owner, id, agent, title, incognito, opening) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (thread) DO UPDATE SET updated_at = now(), archived = false, "
            "incognito = c.incognito OR EXCLUDED.incognito, opening = CASE "
            "WHEN c.named OR json_array_length(c.opening) >= %s THEN c.opening "
            "ELSE (c.opening::jsonb || EXCLUDED.opening::jsonb)::json END "
            f"WHERE c.deleted_at IS NULL RETURNING {COLUMNS}",
            (chat.thread, chat.owner, chat.id, chat.agent, chat.title, chat.incognito,
             as_json([] if question is None else [question]), OPENING))

    async def get(self, thread: str) -> Chat | None:
        return await self._one(f"SELECT {COLUMNS} FROM keystone_chat WHERE thread = %s AND deleted_at IS NULL",
                               (thread,))

    async def page(self, owner: str, *, archived: bool, limit: int, after: Place | None = None,
                   without: str | None = None) -> list[Chat]:
        page, place = newest("updated_at", limit, after, id="thread")
        return [Chat(**row) for row in await self.storage.rows(
            f"SELECT {COLUMNS} FROM keystone_chat WHERE owner = %s AND archived = %s AND deleted_at IS NULL "
            f"AND (%s::text IS NULL OR NOT starts_with(id, %s)){page}", (owner, archived, without, without, *place))]

    async def change(self, thread: str, **changes: Any) -> Chat | None:
        if not changes:
            return await self.get(thread)
        return await self._one(
            f"UPDATE keystone_chat SET {', '.join(SETTABLE[name] for name in changes)} "
            f"WHERE thread = %s AND deleted_at IS NULL RETURNING {COLUMNS}", (*changes.values(), thread))

    async def name(self, thread: str, title: str) -> bool:
        return await self._one(
            f"UPDATE keystone_chat SET {SETTABLE['title']} WHERE thread = %s AND NOT named AND deleted_at IS NULL "
            f"RETURNING {COLUMNS}", (title, thread)) is not None

    async def delete(self, thread: str) -> bool:
        gone = await self._one(
            "UPDATE keystone_chat SET deleted_at = now(), title = '', opening = '[]' WHERE thread = %s "
            f"AND deleted_at IS NULL RETURNING {COLUMNS}", (thread,)) is not None
        await self.storage.do("DELETE FROM keystone_exchange WHERE thread = %s", (thread,))
        return gone

    async def deleted(self, thread: str) -> bool:
        return await self.storage.row("SELECT 1 FROM keystone_chat WHERE thread = %s AND deleted_at IS NOT NULL",
                                      (thread,)) is not None

    async def say(self, thread: str, said: Sequence[Exchange]) -> None:
        async with self.storage.connection() as conn, conn.transaction():
            chat = await (await conn.execute(  # held, so that a chat deleted meanwhile takes this along
                "UPDATE keystone_chat SET searchable = true WHERE thread = %s AND deleted_at IS NULL RETURNING owner",
                (thread,))).fetchone()
            if chat is None:
                return
            if said:  # a question that was changed took those after it away
                await conn.execute("DELETE FROM keystone_exchange WHERE thread = %s AND at >= %s AND id <> ALL(%s)",
                                   (thread, said[0].at, [one.id for one in said]))
            kept = {row["id"]: row["mark"] for row in await (await conn.execute(
                "SELECT id, md5(question || answer) AS mark FROM keystone_exchange WHERE thread = %s", (thread,)
                )).fetchall()}
            for one in said:
                if kept.get(one.id) != md5((one.question + one.answer).encode(), usedforsecurity=False).hexdigest():
                    await conn.execute(
                        "INSERT INTO keystone_exchange (thread, id, owner, question, answer, at, words) "
                        "VALUES (%s, %s, %s, %s, %s, %s, array_to_tsvector(%s::text[])) ON CONFLICT (thread, id) "
                        "DO UPDATE SET question = EXCLUDED.question, answer = EXCLUDED.answer, at = EXCLUDED.at, "
                        "words = EXCLUDED.words",
                        (thread, one.id, chat["owner"], one.question, one.answer, one.at, one.words))

    async def unsearched(self, owner: str, limit: int) -> list[Chat]:
        return await self._open_ones("owner = %s AND NOT searchable ORDER BY updated_at DESC LIMIT %s", (owner, limit))

    async def _open_ones(self, where: str, values: tuple[Any, ...]) -> list[Chat]:
        return [Chat(**row) for row in await self.storage.rows(
            f"SELECT {COLUMNS} FROM keystone_chat WHERE deleted_at IS NULL AND NOT incognito AND {where}", values)]

    async def search(self, owner: str, wanted: list[str], limit: int) -> Found:
        titled = {row["thread"] for row in await self.storage.rows(
            "SELECT thread, title FROM keystone_chat WHERE owner = %s AND deleted_at IS NULL", (owner,))
            if has(words_in(row["title"]), wanted)}
        said = {row.pop("thread"): Exchange(**row) for row in await self.storage.rows(
            "SELECT * FROM (SELECT DISTINCT ON (thread) e.thread, e.id, e.question, e.answer, e.at "
            "FROM keystone_exchange e JOIN keystone_chat c USING (thread) "
            "WHERE e.owner = %s AND e.words @@ %s::tsquery AND NOT c.incognito ORDER BY thread, e.at DESC) AS last "
            "ORDER BY at DESC LIMIT %s", (owner, " & ".join(f"'{word}':*" for word in wanted), limit))}
        chats = await self._open_ones("thread = ANY(%s)", ([*titled | said.keys()],))
        return _in_order(chats, titled, said, limit)

    async def _one(self, query: str, values: tuple[Any, ...]) -> Chat | None:
        row = await self.storage.row(query, values)
        return Chat(**row) if row else None
