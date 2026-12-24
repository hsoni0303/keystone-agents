"""Orders to a run that works on another server. The server that has the run takes each once and says whether it did it;
who gave it waits for that, and withdraws one that nobody has taken."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from keystone.storage.database import Storage
from keystone.storage.shared import as_json


@dataclass(frozen=True)
class Order:
    id: int
    thread: str
    run_id: str
    kind: str
    body: dict[str, Any]


class Orders:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def give(self, thread: str, run_id: str, kind: str, body: dict[str, Any]) -> int:
        (made,) = await self.storage.rows(
            "INSERT INTO keystone_order (thread, run_id, kind, body) VALUES (%s, %s, %s, %s) RETURNING id",
            (thread, run_id, kind, as_json(body)))
        return int(made["id"])

    async def take(self, server: str) -> list[Order]:
        """What is asked of the runs this server works on, each once and in order."""
        rows = await self.storage.rows(
            "UPDATE keystone_order o SET taken = true FROM keystone_run r WHERE r.thread = o.thread "
            "AND r.run_id = o.run_id AND r.server = %s AND r.outcome IS NULL AND NOT o.taken "
            "RETURNING o.id, o.thread, o.run_id, o.kind, o.body", (server,))
        return sorted((Order(**row) for row in rows), key=lambda order: order.id)

    async def answer(self, order: int, done: bool) -> None:
        await self.storage.do("UPDATE keystone_order SET done = %s WHERE id = %s", (done, order))

    async def answered(self, order: int) -> bool | None:
        """Whether it was done; None while nobody has said."""
        row = await self.storage.row("DELETE FROM keystone_order WHERE id = %s AND done IS NOT NULL RETURNING done",
                                     (order,))
        return None if row is None else bool(row["done"])

    async def taken(self, order: int) -> bool:
        row = await self.storage.row("SELECT taken FROM keystone_order WHERE id = %s", (order,))
        return row is not None and bool(row["taken"])

    async def withdraw(self, order: int) -> bool:
        """Take back an order nobody has taken; False when it is being done."""
        return bool(await self.storage.do("DELETE FROM keystone_order WHERE id = %s AND NOT taken", (order,)))
