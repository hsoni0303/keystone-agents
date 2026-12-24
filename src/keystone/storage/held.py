"""What a chat's runs hold, in the database: every result, and notes on the run that works or waits now.

A run that waits for the person is taken by one answer only, whichever process it reaches. The taker has `TAKE_SECONDS`
to go on with it; one that ended before it did leaves the run waiting again."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any, NamedTuple

from keystone.storage.database import Storage
from keystone.storage.shared import as_json

TAKE_SECONDS = 60


class Waiting(NamedTuple):
    """A waiting run that was taken: `mark` tells this wait from any other of the chat."""

    mark: str
    notes: dict[str, Any]


class HeldRuns:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def save(self, thread: str, notes: dict[str, Any], results: Mapping[str, str | None], *,
                   waiting: str | None = None, begins: bool = False, agents: dict[str, Any] | None = None) -> bool:
        """Keep the run's notes and the results that are new or changed (as JSON) or gone (None), all or nothing.
        `agents`, given once when the run begins, are the versions of the agents it works with.

        A run that works passes no `waiting`. One that begins to wait passes the mark of this wait with `begins`. Work
        that goes on beside a waiting run passes the mark alone: once the run was taken elsewhere, nothing of it is
        kept (False)."""
        return await self.storage.patiently(partial(self._save, thread, notes, results, waiting, begins, agents))

    async def _save(self, thread: str, notes: dict[str, Any], results: Mapping[str, str | None], waiting: str | None,
                    begins: bool, agents: dict[str, Any] | None) -> bool:
        async with self.storage.connection() as conn, conn.transaction(), conn.cursor() as cursor:
            if waiting is not None and not begins:
                await cursor.execute("UPDATE keystone_held_run SET notes = %s, updated_at = now() WHERE thread = %s "
                                     "AND waiting = %s AND taken_at IS NULL", (as_json(notes), thread, waiting))
                if not cursor.rowcount:
                    return False
            else:
                await cursor.execute(
                    "INSERT INTO keystone_held_run AS held (thread, notes, waiting, agents) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (thread) DO UPDATE SET notes = EXCLUDED.notes, waiting = EXCLUDED.waiting, "
                    "agents = coalesce(EXCLUDED.agents, held.agents), taken_at = NULL, updated_at = now()",
                    (thread, as_json(notes), waiting, as_json(agents) if agents is not None else None))
            if gone := [rid for rid, doc in results.items() if doc is None]:
                await cursor.execute("DELETE FROM keystone_result WHERE thread = %s AND id = ANY(%s)", (thread, gone))
            if kept := [(thread, rid, doc) for rid, doc in results.items() if doc is not None]:
                await cursor.executemany(
                    "INSERT INTO keystone_result (thread, id, doc) VALUES (%s, %s, %s::json) "
                    "ON CONFLICT (thread, id) DO UPDATE SET doc = EXCLUDED.doc", kept)
        return True

    async def results(self, thread: str) -> dict[str, dict[str, Any]]:
        """Every result the chat holds, by id, in the order they were made."""
        rows = await self.storage.rows("SELECT id, doc FROM keystone_result WHERE thread = %s ORDER BY position",
                                       (thread,))
        return {row["id"]: row["doc"] for row in rows}

    async def notes(self, thread: str) -> dict[str, Any] | None:
        row = await self.storage.row("SELECT notes FROM keystone_held_run WHERE thread = %s", (thread,))
        return row["notes"] if row else None

    async def agents(self, thread: str) -> dict[str, Any] | None:
        """The versions of the agents that the chat's last run began with."""
        row = await self.storage.row("SELECT agents FROM keystone_held_run WHERE thread = %s", (thread,))
        return row["agents"] if row else None

    async def take(self, thread: str) -> Waiting | None:
        """The chat's waiting run, for whoever asks first; None when nothing waits."""
        row = await self.storage.row(
            "UPDATE keystone_held_run SET taken_at = now() WHERE thread = %s AND waiting IS NOT NULL "
            "AND (taken_at IS NULL OR taken_at < now() - make_interval(secs => %s)) RETURNING waiting, notes",
            (thread, TAKE_SECONDS))
        return Waiting(row["waiting"], row["notes"]) if row else None

    async def forget(self, thread: str) -> None:
        """The chat is deleted."""
        async with self.storage.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM keystone_result WHERE thread = %s", (thread,))
            await conn.execute("DELETE FROM keystone_held_run WHERE thread = %s", (thread,))
