"""What each person's questions have used, by day, and each chat's: in this process, or in Postgres where every server
counts into the same."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol

from keystone.models import Used
from keystone.storage.database import Storage


class Day(Used):
    """What a person used on one day, and how much more than the day's limit they let it go on for."""

    day: date
    more_cost: float = 0.0
    more_tokens: int = 0


class SpendingStore(Protocol):
    async def add(self, owner: str, day: date, thread: str, used: Used) -> tuple[Day, Used]:
        """Add to the person's day and to the chat; what both come to now, whoever else added to them."""
        ...

    async def of_day(self, owner: str, day: date) -> Day: ...

    async def allow(self, owner: str, day: date, *, cost: float = 0.0, tokens: int = 0) -> None:
        """The person's day may be this much over its limit."""
        ...

    async def days(self, owner: str, since: date) -> list[Day]:
        """The person's days on which something was used, the newest first."""
        ...

    async def of_chat(self, thread: str) -> Used: ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted. What it used still counts for its person's days."""
        ...

    async def tidy(self, before: date) -> int:
        """Delete everybody's days before this one."""
        ...


class SpendingHere:
    """Counted in this process."""

    def __init__(self) -> None:
        self._days: dict[tuple[str, date], Day] = {}
        self._chats: dict[str, Used] = {}

    async def add(self, owner: str, day: date, thread: str, used: Used) -> tuple[Day, Used]:
        before = await self.of_day(owner, day)
        theirs = self._days[owner, day] = before.model_copy(update=dict(Used.__add__(before, used)))
        chat = self._chats[thread] = await self.of_chat(thread) + used
        return theirs, chat

    async def of_day(self, owner: str, day: date) -> Day:
        return self._days.get((owner, day)) or Day(day=day)

    async def allow(self, owner: str, day: date, *, cost: float = 0.0, tokens: int = 0) -> None:
        before = await self.of_day(owner, day)
        self._days[owner, day] = before.model_copy(update={
            "more_cost": before.more_cost + cost, "more_tokens": before.more_tokens + tokens})

    async def days(self, owner: str, since: date) -> list[Day]:
        theirs = [found for (whose, day), found in self._days.items() if whose == owner and day >= since]
        return sorted(theirs, key=lambda d: d.day, reverse=True)

    async def of_chat(self, thread: str) -> Used:
        return self._chats.get(thread, Used())

    async def leave_chat(self, thread: str) -> None:
        self._chats.pop(thread, None)

    async def tidy(self, before: date) -> int:
        old = [key for key in self._days if key[1] < before]
        for key in old:
            del self._days[key]
        return len(old)


COUNTS = tuple(Used.model_fields)
"""The columns both tables have."""


def _added(table: str, key: tuple[str, ...]) -> str:
    """Adds to a row, or makes it: one statement, so two servers that add at once both count."""
    columns = (*key, *COUNTS)
    return (f"INSERT INTO {table} AS kept ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) "  # noqa: S608
            f"ON CONFLICT ({', '.join(key)}) DO UPDATE SET "
            f"{', '.join(f'{c} = kept.{c} + excluded.{c}' for c in COUNTS)} RETURNING *")


ADD_DAY = _added("keystone_spent_day", ("owner", "day"))
ADD_CHAT = _added("keystone_spent_chat", ("thread",))


def _used(row: dict[str, Any] | None) -> Used:
    return Used.model_validate({c: row[c] for c in COUNTS}) if row else Used()


def _day(row: dict[str, Any]) -> Day:
    return Day.model_validate({k: v for k, v in row.items() if k != "owner"})


class LastingSpending:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def add(self, owner: str, day: date, thread: str, used: Used) -> tuple[Day, Used]:
        counts = tuple(used.model_dump().values())
        async with self.storage.connection() as conn, conn.transaction():
            theirs = await (await conn.execute(ADD_DAY, (owner, day, *counts))).fetchone()
            chat = await (await conn.execute(ADD_CHAT, (thread, *counts))).fetchone()
        assert theirs is not None
        return _day(theirs), _used(chat)

    async def of_day(self, owner: str, day: date) -> Day:
        row = await self.storage.row("SELECT * FROM keystone_spent_day WHERE owner = %s AND day = %s", (owner, day))
        return _day(row) if row else Day(day=day)

    async def allow(self, owner: str, day: date, *, cost: float = 0.0, tokens: int = 0) -> None:
        await self.storage.do(
            "INSERT INTO keystone_spent_day AS kept (owner, day, more_cost, more_tokens) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (owner, day) DO UPDATE SET more_cost = kept.more_cost + excluded.more_cost, "
            "more_tokens = kept.more_tokens + excluded.more_tokens", (owner, day, cost, tokens))

    async def days(self, owner: str, since: date) -> list[Day]:
        rows = await self.storage.rows("SELECT * FROM keystone_spent_day WHERE owner = %s AND day >= %s "
                                       "ORDER BY day DESC", (owner, since))
        return [_day(row) for row in rows]

    async def of_chat(self, thread: str) -> Used:
        return _used(await self.storage.row("SELECT * FROM keystone_spent_chat WHERE thread = %s", (thread,)))

    async def leave_chat(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_spent_chat WHERE thread = %s", (thread,))

    async def tidy(self, before: date) -> int:
        return await self.storage.do("DELETE FROM keystone_spent_day WHERE day < %s", (before,))
