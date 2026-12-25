"""LangGraph's checkpoints in Postgres, saved where a run can go on from.

A graph with middleware is mostly small steps: each look before and after a model call is one, and LangGraph saves the
whole state after each. Such a look costs nothing to repeat. So a state is saved only when something else comes next (a
model call, a tool, a node of a graph of your own), when the run stops, waits or fails, and at the latest
`HOLD_SECONDS` after it came to be: a run whose process dies makes at most the last looks again, never a model call or
a tool that had ended."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import WRITES_IDX_MAP
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from keystone.storage.states import TAKES_STATES

HOLD_SECONDS = 1.0
"""The longest that a state is not saved."""
LOOK = re.compile(r"\.(before|after)_(agent|model)$")
"""The nodes that LangChain makes of a middleware's looks."""
NEXT, TASKS = "branch:to:", "__pregel_tasks"
"""Where a state says which nodes come next."""
DELTAS = "counters_since_delta_snapshot"
"""In the metadata of a graph with channels that are kept as changes."""

Key = tuple[str, str]


@dataclass
class _Held:
    """A state that is not saved yet."""

    config: Any
    """With the id of the state saved before it."""
    checkpoint: Any
    metadata: Any
    versions: dict[str, Any]
    """What changed since that one."""


def _is_whole(checkpoint: Any, metadata: Any) -> bool:
    """Whether the state stands for itself; one that says only what was added builds on each before it."""
    return DELTAS not in metadata and not any(
        type(value).__module__ == "langgraph.checkpoint.serde.types" for value in checkpoint["channel_values"].values())


def _next(checkpoint: Any) -> list[str]:
    values = checkpoint["channel_values"]
    return [name for name in values if name.startswith(NEXT)] + [TASKS] * bool(values.get(TASKS))


def _only_looks_next(checkpoint: Any) -> bool:
    return bool(following := _next(checkpoint)) and all(map(LOOK.search, following))


class SparingSaver(AsyncPostgresSaver):
    def __init__(self, pool: Any, patiently: Callable[[Callable[[], Awaitable[Any]]], Awaitable[Any]], *,
                 serde: Any = None) -> None:
        """`patiently` does again what the database was away for; saving a state twice is saving it once."""
        super().__init__(pool, serde=serde)
        self._pool = pool
        self._patiently = patiently
        self._held: dict[Key, _Held] = {}
        self._timers: dict[Key, asyncio.TimerHandle] = {}
        self._saving: dict[Key, asyncio.Task[Any]] = {}
        self._whole: set[Key] = set()
        """Whose states stand for themselves, while a run works on them."""

    async def aput(self, config: Any, checkpoint: Any, metadata: Any, new_versions: Any) -> Any:
        key = _key(config)
        before = self._held.get(key)
        if before is not None and before.checkpoint["id"] != config["configurable"].get("checkpoint_id"):
            await self.settle(key[0])  # this state follows another one
            before = None
        if before is not None:
            new_versions = before.versions | new_versions
            config = before.config
        state = _Held(config, checkpoint, metadata, new_versions)
        whole = _is_whole(checkpoint, metadata)
        if whole and metadata.get("source") == "loop" and _only_looks_next(checkpoint):
            self._whole.add(key)
            self._held[key] = state
            if key not in self._timers:
                self._timers[key] = asyncio.get_running_loop().call_later(HOLD_SECONDS, self._save_later, key)
            return {"configurable": {"thread_id": key[0], "checkpoint_ns": key[1], "checkpoint_id": checkpoint["id"]}}
        self._let_go(key)
        if not whole or not _next(checkpoint):
            self._whole.discard(key)
        return await self._save(state)

    async def aput_writes(self, config: Any, writes: Sequence[tuple[str, Any]], task_id: str, task_path: str = ""
                          ) -> None:
        key = _key(config)
        if key in self._whole and LOOK.search(task_path) and not any(name in WRITES_IDX_MAP for name, _ in writes):
            return  # what a look found is in the next state
        held = self._held.get(key)
        if held is not None and held.checkpoint["id"] == config["configurable"]["checkpoint_id"]:
            self._let_go(key)
            await self._save(held)
        keep = super().aput_writes
        await self._patiently(lambda: keep(config, writes, task_id, task_path))

    async def aget_tuple(self, config: Any) -> Any:
        await self.settle(config["configurable"]["thread_id"])
        read = super().aget_tuple
        return await self._patiently(lambda: read(config))

    async def alist(self, config: Any, **options: Any) -> AsyncIterator[Any]:
        for thread in [config["configurable"]["thread_id"]] if config else {thread for thread, _ in self._held}:
            await self.settle(thread)
        async for found in super().alist(config, **options):
            yield found

    async def adelete_thread(self, thread_id: str) -> None:
        for key in [k for k in self._held if k[0] == thread_id]:
            self._let_go(key)
        await self.settle(thread_id)
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(TAKES_STATES, {"thread": thread_id})
            await AsyncPostgresSaver(conn).adelete_thread(thread_id)

    async def settle(self, thread: str | None = None) -> None:
        """Save what is held of this chat, or of all."""
        self._whole = {k for k in self._whole if thread not in (None, k[0])}
        for key in [k for k in self._held if thread in (None, k[0])]:
            self._save_later(key)
        if saving := [task for key, task in self._saving.items() if thread in (None, key[0])]:
            await asyncio.gather(*saving)

    def _let_go(self, key: Key) -> _Held | None:
        if timer := self._timers.pop(key, None):
            timer.cancel()
        return self._held.pop(key, None)

    def _save_later(self, key: Key) -> None:
        if (held := self._let_go(key)) is None:
            return
        task = self._saving[key] = asyncio.create_task(self._save(held))
        task.add_done_callback(lambda done: self._saving.pop(key, None) if self._saving.get(key) is done else None)

    async def _save(self, state: _Held) -> Any:
        keep = super().aput
        return await self._patiently(lambda: keep(state.config, state.checkpoint, state.metadata, state.versions))


def _key(config: Any) -> Key:
    return config["configurable"]["thread_id"], config["configurable"].get("checkpoint_ns", "")
