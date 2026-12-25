"""What is kept of a task besides its runs: which runs it is made of and where its end is to be sent. It lives in the
project's LangGraph store (memory, the database, or a store of your own), so it needs no table; how the task stands is
read from its runs, never from here."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from keystone.core.principal import owner_of

if TYPE_CHECKING:
    from langgraph.store.base import BaseStore

ROOT = "keystone_a2a"
PREFIX = "a2a"
ANYONE = "-"
"""The caller of a request that came without a key, where that is allowed."""
AT_ONCE = 500


@dataclass(frozen=True)
class Asker:
    """For whom, through which app and to which agent: nobody reaches the tasks of another."""

    owner: str
    """The person's hashed id."""
    caller: str
    agent: str

    @property
    def namespace(self) -> tuple[str, ...]:
        return ROOT, self.owner, self.caller, self.agent

    def chat(self, context_id: str) -> str:
        """The person's chat that a context is."""
        return f"{PREFIX}.{self.caller}.{self.agent}.{context_id}"

    def thread(self, context_id: str) -> str:
        return f"{self.owner}.{self.chat(context_id)}"


def asker_of(thread: str) -> tuple[Asker, str] | None:
    """Who asked in a stored chat, and in which context; None for a chat that did not come over A2A."""
    owner, parts = owner_of(thread), thread.split(".", 4)
    return (Asker(owner, parts[2], parts[3]), parts[4]) if owner and len(parts) == 5 and parts[1] == PREFIX else None


@dataclass
class TaskRecord:
    id: str
    context_id: str
    runs: list[str]
    """The runs it is made of: the first has the task's id, each reply that it waited for began another."""
    base: str
    """This server's address as the caller reached it."""
    push: list[dict[str, Any]] = field(default_factory=list)
    updated: int = field(default_factory=time.time_ns)
    ended: str | None = None
    """How its last run ended, for when that run is no longer kept."""
    given_up: bool = False
    """It was stopped while it waited, or another task was begun in its context then."""


class TaskRecords:
    """`store` gives the store in use: opening the database puts its own in place."""

    def __init__(self, store: Callable[[], BaseStore]) -> None:
        self.store = store

    async def get(self, asker: Asker, task_id: str) -> TaskRecord | None:
        found = await self.store().aget(asker.namespace, task_id)
        return TaskRecord(**found.value) if found is not None else None

    async def put(self, asker: Asker, task: TaskRecord) -> None:
        task.updated = time.time_ns()
        await self.store().aput(asker.namespace, task.id, asdict(task), index=False)

    async def drop(self, asker: Asker, task_id: str) -> None:
        await self.store().adelete(asker.namespace, task_id)

    async def of_run(self, asker: Asker, run_id: str) -> TaskRecord | None:
        """The task that a run belongs to."""
        found = await self.get(asker, run_id) or await self.get(asker, run_id.rpartition("-")[0] or run_id)
        return found if found is not None and run_id in found.runs else None

    async def all(self, asker: Asker, context_id: str | None = None) -> list[TaskRecord]:
        """The asker's tasks, the one that changed last first."""
        found: list[TaskRecord] = []
        chosen = {"context_id": context_id} if context_id else None
        while len(page := await self.store().asearch(asker.namespace, filter=chosen, limit=AT_ONCE,
                                                     offset=len(found))) == AT_ONCE:
            found += [TaskRecord(**item.value) for item in page]
        found += [TaskRecord(**item.value) for item in page]
        return sorted(found, key=lambda t: (t.updated, t.id), reverse=True)
