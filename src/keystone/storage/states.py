"""Which of a chat's states stay in the database.

LangGraph keeps every state a chat was ever in, each with all messages up to then, so a chat's states grow with the
square of its length. When a question has ended, only the state it ended with is of use: the next question goes on from
it, and an earlier question that is changed goes on from the one before it. The steps between are deleted, as
LangGraph's own `prune` does it, which keeps the newest state only."""

from __future__ import annotations

from typing import Any

ENDED = "keystone_ended"
"""In the metadata of a state with which a question ended."""

TAKES_STATES = "SELECT pg_advisory_xact_lock(hashtext('keystone_states'), hashtext(%(thread)s))"
"""Waits until nobody else deletes states of this chat: two that delete the same rows, each in its own order, would wait
for each other for ever."""
TAKES_STATES_IF_FREE = TAKES_STATES.replace("pg_advisory", "pg_try_advisory").replace("SELECT", "SELECT 1 WHERE")

MARK = """
UPDATE checkpoints SET metadata = metadata || jsonb_build_object(%(mark)s::text, true)
WHERE thread_id = %(thread)s AND checkpoint_ns = '' AND checkpoint_id = (
    SELECT max(checkpoint_id) FROM checkpoints WHERE thread_id = %(thread)s AND checkpoint_ns = '')
"""
BUILDS_ON_OTHERS = """
SELECT 1 FROM checkpoints WHERE thread_id = %(thread)s
AND (metadata ? 'counters_since_delta_snapshot' OR metadata ? 'delta_writes_versioned') LIMIT 1
"""
GONE = """
WITH ended AS (
    SELECT checkpoint_id, row_number() OVER (ORDER BY checkpoint_id DESC) AS place
    FROM checkpoints WHERE thread_id = %(thread)s AND checkpoint_ns = '' AND metadata ? %(mark)s)
SELECT checkpoint_id FROM checkpoints
WHERE thread_id = %(thread)s AND checkpoint_ns = ''
AND checkpoint_id < (SELECT max(checkpoint_id) FROM ended)
AND checkpoint_id > (SELECT min(checkpoint_id) FROM checkpoints WHERE thread_id = %(thread)s AND checkpoint_ns = '')
AND checkpoint_id NOT IN (SELECT checkpoint_id FROM ended WHERE place <= %(most)s)
"""
CALLS = """
SELECT DISTINCT checkpoint_ns FROM checkpoints
WHERE thread_id = %(thread)s AND checkpoint_ns LIKE '%%:%%' AND metadata -> 'parents' ->> '' = ANY(%(gone)s)
"""
"""The graphs that were called at one of these steps, and have ended with it."""
CALLED = (
    "DELETE FROM checkpoints WHERE thread_id = %(thread)s AND checkpoint_ns = ANY(%(calls)s)",
    "DELETE FROM checkpoint_writes WHERE thread_id = %(thread)s AND checkpoint_ns = ANY(%(calls)s)",
    "DELETE FROM checkpoint_blobs WHERE thread_id = %(thread)s AND checkpoint_ns = ANY(%(calls)s)")
WRITES = """
DELETE FROM checkpoint_writes WHERE thread_id = %(thread)s AND checkpoint_ns = '' AND checkpoint_id = ANY(%(gone)s)
"""
STATES = """
WITH deleted AS (
    DELETE FROM checkpoints WHERE thread_id = %(thread)s AND checkpoint_ns = '' AND checkpoint_id = ANY(%(gone)s)
    RETURNING checkpoint -> 'channel_versions' AS versions),
freed AS (SELECT DISTINCT v.key AS channel, v.value AS version FROM deleted, jsonb_each_text(versions) AS v),
used AS (
    SELECT DISTINCT v.key AS channel, v.value AS version
    FROM checkpoints c, jsonb_each_text(c.checkpoint -> 'channel_versions') AS v
    WHERE c.thread_id = %(thread)s AND c.checkpoint_ns = '' AND c.checkpoint_id <> ALL(%(gone)s))
DELETE FROM checkpoint_blobs b USING freed f
WHERE b.thread_id = %(thread)s AND b.checkpoint_ns = '' AND b.channel = f.channel AND b.version = f.version
AND NOT EXISTS (SELECT 1 FROM used u WHERE u.channel = f.channel AND u.version = f.version)
"""
"""The states, and the values that no other state has."""
PARENTS = """
UPDATE checkpoints SET parent_checkpoint_id = NULL
WHERE thread_id = %(thread)s AND checkpoint_ns = '' AND parent_checkpoint_id = ANY(%(gone)s)
"""


async def mark_ended(conn: Any, thread: str) -> None:
    """A question of the chat ended with its newest state."""
    await conn.execute(MARK, {"thread": thread, "mark": ENDED})


async def delete_steps(conn: Any, thread: str, most: int) -> int:
    """Delete the steps between the states the chat's questions ended with, but for the first state, and of those the
    ones before the last `most`. How many went. All statements see the chat as it was at the first, so that what a run
    saves meanwhile is left alone."""
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        if not await (await conn.execute(TAKES_STATES_IF_FREE, {"thread": thread})).fetchone():
            return 0  # another server does it, or the chat is being deleted
        if await (await conn.execute(BUILDS_ON_OTHERS, {"thread": thread})).fetchone():
            return 0
        rows = await (await conn.execute(GONE, {"thread": thread, "most": most, "mark": ENDED})).fetchall()
        about: dict[str, Any] = {"thread": thread, "gone": [row["checkpoint_id"] for row in rows]}
        if not rows:
            return 0
        called = await (await conn.execute(CALLS, about)).fetchall()
        about["calls"] = [row["checkpoint_ns"] for row in called]
        for statement in (*CALLED, WRITES, STATES, PARENTS):
            await conn.execute(statement, about)
        return len(rows)
