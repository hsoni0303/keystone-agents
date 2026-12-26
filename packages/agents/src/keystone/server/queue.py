"""A thread's queue: questions the person sends while a run works wait their turn instead of starting a second run
on the same thread. When a run ends with its answer, the next queued question starts on its own, as run `q-<id>`, so
the client can attach to it with the re-attach route. The person can edit, reorder, remove and clear what waits, start
one now, send one to the running question instead, and pause the queue.

A run that was stopped, failed, or asks the person something pauses a queue that holds questions: what the person
does about it comes first. `paused_because` says which, and only the person starts the queue again. A queue paused
that way is no longer paused once it is empty.

Messages sent to a run that ended before anyone read them (`unread`) wait here too: the person asks them as questions
or drops them. They never become questions by themselves.

Queues are kept by the stored thread (the person's hashed id is part of it), in memory or in the database, like the
runs. A question is started before it leaves the queue, and its run id can be used once: whatever stops in between, it
is neither lost nor asked twice. The person's token is never written down: a question that another server starts needs
one again (`AuthProvider.again`), else it waits for the person (`signed_out`)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from keystone.core.errors import NotFoundError
from keystone.core.hashing import new_id
from keystone.core.mailbox import Letter
from keystone.core.principal import Principal, kept_person, owner_of
from keystone.server.errors import Refused
from keystone.server.run import Run, RunBusyError, RunsFullError
from keystone.server.runs import RunRegistry
from keystone.storage import QueuesHere, QueueStore

log = logging.getLogger("keystone.server")
PERSON = "person"
SIGNED_OUT = "signed_out"
BEGINS_S = 10.0
"""How long a client that comes early waits for a question that was handed on to start."""


@dataclass
class Queued:
    id: str
    text: str
    agent: str
    thread_id: str
    person: dict[str, Any]
    """Who asked, without their token."""
    by_agent: bool = False
    """An agent asked it for them, in a thread it opened."""
    incognito: bool = False
    depth: str | None = None
    """The step of `depth:` it is worked on at."""
    instead: str | None = None
    """The id of a question that is answered anew, by this agent: the run that handed it on is ending."""

    props: dict[str, Any] = field(default_factory=dict)
    """What else the request says that asks it (`forwardedProps`)."""

    @property
    def run_id(self) -> str:
        return f"q-{self.id}"

    def public(self, position: int) -> dict[str, Any]:
        return {"id": self.id, "text": self.text, "agent": self.agent, "position": position, "run_id": self.run_id}


@dataclass
class ThreadQueue:
    items: list[Queued] = field(default_factory=list)
    paused: str | None = None
    """Why it is paused: the person did it, or how the run before it ended."""
    unread: list[dict[str, str]] = field(default_factory=list)
    """Each message nobody read (`id`, `text`), the `agent` it was for, and how that run ended (`why`)."""

    @classmethod
    def of(cls, doc: dict[str, Any]) -> ThreadQueue:
        return cls(items=[Queued(**item) for item in doc.get("items", [])], paused=doc.get("paused"),
                   unread=list(doc.get("unread", [])))

    def doc(self) -> dict[str, Any]:
        """As it is kept; nothing when there is nothing to keep."""
        paused = self.paused if self.items or self.paused == PERSON else None
        return asdict(self) | {"paused": paused} if self.items or paused or self.unread else {}


Starter = Callable[[Queued, Principal], Awaitable[Run]]
"""Starts a queued question as a run (the server builds the agent and the AG-UI input)."""


async def _nobody_again(_: dict[str, Any]) -> Principal | None:
    return None


async def _always(_: str) -> bool:
    return True


class Queues:
    def __init__(self, runs: RunRegistry, start: Starter, *, most: int = 20, store: QueueStore | None = None,
                 again: Callable[[dict[str, Any]], Awaitable[Principal | None]] = _nobody_again) -> None:
        """`again` finds the person of a question that was queued on another server."""
        self.runs = runs
        self.start = start
        self.most = most
        self.store: QueueStore = store or QueuesHere()
        self.again = again
        self._people: dict[str, dict[str, Principal]] = {}
        """Who asked each question queued here, by thread and question, as they were signed in."""
        self.free: Callable[[str], Awaitable[bool]] = _always
        """Whether what a chat's first question waits for has ended (`Placed.after`)."""
        runs.on_done.append(self._after_run)

    @contextlib.asynccontextmanager
    async def _held(self, thread: str) -> AsyncIterator[ThreadQueue]:
        async with self.store.held(thread) as doc:
            queue = ThreadQueue.of(doc)
            yield queue
            doc.clear()
            doc.update(queue.doc())
        waiting = {item.id for item in queue.items}
        people = {k: v for k, v in self._people.pop(thread, {}).items() if k in waiting}
        if people:
            self._people[thread] = people

    async def add(self, thread: str, text: str, *, agent: str, thread_id: str, principal: Principal,
                  by_agent: bool = False, incognito: bool = False, depth: str | None = None, id: str | None = None,
                  release: bool = False, instead: str | None = None, props: dict[str, Any] | None = None
                  ) -> tuple[Queued, int]:
        """Queue a question; it starts at once when nothing runs on the thread and nothing holds the queue. Returns it
        with its place in the queue, 0 when it has started. With an `id` of its own it is asked once, however often it
        is added. `release`: it is the word that a queue waited for whose last run failed or was stopped.
        `instead`: the question it takes the place of, before all that wait, whatever holds the queue."""
        item = Queued(id or new_id(), text, agent, thread_id, kept_person(principal), by_agent, incognito, depth,
                      instead, props or {})
        latest = await self.runs.latest(thread)
        async with self._held(thread) as queue:
            if item.id in {waiting.id for waiting in queue.items}:
                pass
            elif instead is not None:
                queue.items.insert(0, item)
                self._people.setdefault(thread, {})[item.id] = principal
            else:
                self._append(thread, queue, item, principal, latest.outcome if latest else None)
                if release and queue.paused != PERSON:
                    queue.paused = None
        return item, await self._begun(thread, item)

    def _append(self, thread: str, queue: ThreadQueue, item: Queued, principal: Principal, before: str | None) -> None:
        if len(queue.items) >= self.most:
            raise Refused(422, "queue.full", f"{self.most} questions wait already")
        if not queue.items and before not in (None, "finished"):
            queue.paused = queue.paused or before
        queue.items.append(item)
        self._people.setdefault(thread, {})[item.id] = principal

    async def _begun(self, thread: str, item: Queued) -> int:
        await self.advance(thread)
        items = ThreadQueue.of(await self.store.read(thread)).items
        return items.index(item) + 1 if item in items else 0

    async def holds(self, thread: str) -> bool:
        """Whether a question waits there."""
        return bool(ThreadQueue.of(await self.store.read(thread)).items)

    async def begins(self, thread: str, run_id: str) -> None:
        """Wait while a question that was handed on is about to start as this run: its client follows it at once."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(BEGINS_S):
                while any(item.instead is not None and item.run_id == run_id  # noqa: ASYNC110 - it may start elsewhere
                          for item in ThreadQueue.of(await self.store.read(thread)).items):
                    await asyncio.sleep(0.05)

    async def view(self, thread: str) -> dict[str, Any]:
        found = ThreadQueue.of(await self.store.read(thread))
        running = await self.runs.running(thread)
        return {"paused": found.paused is not None, "paused_because": found.paused,
                "running": running.key[1] if running else None, "most": self.most,
                "items": [item.public(n) for n, item in enumerate(
                    (item for item in found.items if item.instead is None), start=1)],
                "unread": [{k: letter[k] for k in ("id", "text", "why")} for letter in found.unread]}

    async def edit(self, thread: str, item_id: str, *, text: str | None = None, position: int | None = None) -> None:
        """Change a waiting question's text, or move it (positions count from 1; past the end means last)."""
        async with self._held(thread) as queue:
            item = _item(queue, item_id)
            if text is not None:
                item.text = text
            if position is not None:
                queue.items.remove(item)
                queue.items.insert(max(position, 1) - 1, item)

    async def take(self, thread: str, item_id: str, use: Callable[[Queued], Awaitable[bool]]) -> bool:
        """Remove a question once `use` has taken it (the running question gets it as a message)."""
        if not await use(_item(ThreadQueue.of(await self.store.read(thread)), item_id)):
            return False
        await self._started(thread, item_id)
        return True

    async def remove(self, thread: str, item_id: str) -> None:
        async with self._held(thread) as queue:
            queue.items.remove(_item(queue, item_id))

    async def clear(self, thread: str) -> int:
        async with self._held(thread) as queue:
            count = len(queue.items)
            queue.items.clear()
        return count

    async def forget(self, thread: str) -> None:
        """The chat is deleted."""
        async with self._held(thread) as queue:
            queue.items, queue.unread, queue.paused = [], [], None

    async def pause(self, thread: str, paused: bool, *, principal: Principal | None = None) -> None:
        """Hold the queue, or let it go on, for the person who says so: they are signed in now."""
        async with self._held(thread) as queue:
            queue.paused = PERSON if paused else None
            if principal is not None and not paused:
                self._people[thread] = {item.id: principal for item in queue.items}
        if not paused:
            await self.advance(thread)

    async def run_now(self, thread: str, item_id: str, *, principal: Principal) -> Run:
        """Start this question whatever holds the queue; refused while another run works."""
        run = await self.start(_item(ThreadQueue.of(await self.store.read(thread)), item_id), principal)
        await self._started(thread, item_id)
        return run

    async def ask_unread(self, thread: str, letter_id: str, *, thread_id: str, principal: Principal,
                         by_agent: bool = False) -> tuple[Queued, int]:
        """Queue a message nobody read as a question of its own."""
        latest = await self.runs.latest(thread)
        async with self._held(thread) as queue:
            letter = _letter(queue, letter_id)
            item = Queued(new_id(), letter["text"], letter["agent"], thread_id, kept_person(principal), by_agent)
            self._append(thread, queue, item, principal, latest.outcome if latest else None)
            queue.unread.remove(letter)
        return item, await self._begun(thread, item)

    async def drop_unread(self, thread: str, letter_id: str) -> None:
        async with self._held(thread) as queue:
            queue.unread.remove(_letter(queue, letter_id))

    async def advance(self, thread: str) -> Run | None:
        """Start the next waiting question if the thread is free and nothing holds the queue. One that can't start
        keeps its place."""
        while await self.runs.running(thread) is None:
            queue = ThreadQueue.of(await self.store.read(thread))
            if not queue.items or (queue.paused and queue.items[0].instead is None):
                return None
            item = queue.items[0]
            if item.by_agent and not await self.free(thread):
                return None
            try:
                person = self._people.get(thread, {}).get(item.id) or await self.again(item.person)
                if person is None:
                    await self._hold(thread, SIGNED_OUT)
                    return None
                run = await self.start(item, person)
            except (RunBusyError, RunsFullError):  # it starts when a run ends (`_after_run`)
                return None
            except Refused as exc:
                if exc.code == "server.stopping":
                    return None
                if exc.code != "run.id_used":
                    await self._hold(thread, "failed", exc)
                    return None
                await self._started(thread, item.id)  # another server started it, and stopped before it said so
                continue
            except Exception as exc:  # whatever is wrong with starting it, the question is the person's: it stays
                await self._hold(thread, "failed", exc)
                return None
            await self._started(thread, item.id)
            return run
        return None

    async def _hold(self, thread: str, why: str, exc: Exception | None = None) -> None:
        if exc is not None:
            log.warning("a queued question couldn't start; its queue is paused", exc_info=exc)
        async with self._held(thread) as queue:
            queue.paused = queue.paused or why

    async def _started(self, thread: str, item_id: str) -> None:
        async with self._held(thread) as queue:
            queue.items = [item for item in queue.items if item.id != item_id]

    async def _after_run(self, run: Run) -> None:
        thread, outcome = run.key[0], run.outcome or "finished"
        async with self._held(thread) as queue:
            queue.unread += [_unread(letter, run.agent, outcome) for letter in run.unread]
            if outcome != "finished":  # what it handed on is as little wanted as its own answer
                queue.items = [item for item in queue.items if item.instead is None]
            if queue.items and outcome != "finished":
                queue.paused = queue.paused or outcome
        await self.advance(thread)
        for other in await self.store.ready():  # the person's other chats may have waited for this one to end
            if owner_of(other) == owner_of(thread):
                await self.advance(other)


def _unread(letter: Letter, agent: str, why: str) -> dict[str, str]:
    return {"id": letter.id, "text": letter.text, "agent": agent, "why": why}


def _item(queue: ThreadQueue, item_id: str) -> Queued:
    for item in queue.items:
        if item.id == item_id:
            return item
    raise NotFoundError(f"no queued question '{item_id}' (it may have started already)")


def _letter(queue: ThreadQueue, letter_id: str) -> dict[str, str]:
    for letter in queue.unread:
        if letter["id"] == letter_id:
            return letter
    raise NotFoundError(f"no unread message '{letter_id}'")
