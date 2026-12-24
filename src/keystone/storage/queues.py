"""A chat's queue as one document. Whoever changes it holds it meanwhile, so two servers never change it at once."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any, Protocol

from keystone.core.turns import Turns
from keystone.storage.database import Storage
from keystone.storage.shared import as_json


class QueueStore(Protocol):
    def held(self, thread: str) -> contextlib.AbstractAsyncContextManager[dict[str, Any]]:
        """The chat's document, to read and change; what is in it at the end is kept, and an empty one is gone."""
        ...

    async def read(self, thread: str) -> dict[str, Any]:
        """The document as it stands, to look at."""
        ...

    async def ready(self) -> list[str]:
        """The chats with something in their queue and nothing that holds it (`items`, `paused`)."""
        ...


class QueuesHere:
    """Queues kept in this process."""

    def __init__(self) -> None:
        self._docs: dict[str, dict[str, Any]] = {}
        self._turns = Turns()

    @contextlib.asynccontextmanager
    async def held(self, thread: str) -> AsyncIterator[dict[str, Any]]:
        async with self._turns.of(thread):
            doc = self._docs.setdefault(thread, {})
            try:
                yield doc
            finally:
                if not doc:
                    self._docs.pop(thread, None)

    async def read(self, thread: str) -> dict[str, Any]:
        return self._docs.get(thread, {})

    async def ready(self) -> list[str]:
        return [thread for thread, doc in self._docs.items() if doc.get("items") and not doc.get("paused")]


class LastingQueues:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    @contextlib.asynccontextmanager
    async def held(self, thread: str) -> AsyncIterator[dict[str, Any]]:
        async with self.storage.connection() as conn, conn.transaction():
            # one statement, so that the row can't be deleted between making sure it is there and locking it
            row = await (await conn.execute(
                "INSERT INTO keystone_queue (thread, doc) VALUES (%s, '{}') "
                "ON CONFLICT (thread) DO UPDATE SET thread = EXCLUDED.thread RETURNING doc", (thread,))).fetchone()
            doc = row["doc"]
            yield doc
            if doc:
                await conn.execute("UPDATE keystone_queue SET doc = %s WHERE thread = %s", (as_json(doc), thread))
            else:
                await conn.execute("DELETE FROM keystone_queue WHERE thread = %s", (thread,))

    async def read(self, thread: str) -> dict[str, Any]:
        row = await self.storage.row("SELECT doc FROM keystone_queue WHERE thread = %s", (thread,))
        return row["doc"] if row else {}

    async def ready(self) -> list[str]:
        return [row["thread"] for row in await self.storage.rows(
            "SELECT thread FROM keystone_queue WHERE json_array_length(doc->'items') > 0 AND doc->>'paused' IS NULL")]
