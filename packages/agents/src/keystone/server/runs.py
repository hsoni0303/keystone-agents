"""Runs that outlive the request. A run is started as a task of its own and its events are kept, so closing the
tab doesn't stop it, and the person can re-attach: replay from the last event they saw, then follow it live.

A run ends once, in one place (`_end`), however it ends: with its answer, waiting for the person, failed or stopped.
There its outcome is set, messages nobody read are said (`keystone.steer.unread`), and its last event goes out.
After that it can't be stopped any more.

Runs are keyed by the stored thread (which carries the person's hashed id, see `thread_key`) and the run id, so nobody
reaches another person's run. The events of finished runs are kept for `retain_seconds`, then dropped; with a database
they are kept there, and here only for a moment.

Without a database the registry is this process's memory. With one (`records`), every event is in the database before
anyone sees it, so any server can replay a run and follow one that works elsewhere, and a run whose server stopped goes
on in another with the next number (`keystone.server.upkeep`)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import statistics
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from functools import partial
from typing import Any

from ag_ui.core import BaseEvent, CustomEvent, EventType, RunErrorEvent

from keystone.core.depth import NORMAL
from keystone.core.events import Event
from keystone.core.http import apart
from keystone.core.mailbox import Letter
from keystone.core.principal import owner_of
from keystone.server.errors import Refused
from keystone.server.run import (
    INTERRUPT,
    KEEPALIVE,
    LAST,
    Outcome,
    Run,
    RunBusyError,
    RunKey,
    RunsFullError,
    as_custom,
    as_kept,
    from_kept,
    id_used,
    nobody,
    nothing,
    run_failed,
)
from keystone.storage import RunRecord, RunRecords, StorageError, TooManyRunsError
from keystone.storage.runs import USUAL_FROM, USUAL_OF

log = logging.getLogger("keystone.server")

LOOK_S = 0.5
"""How often the events of a run on another server are looked for."""
STORE_TRIES = 5
ENDING_S = 10.0
"""How long a run may take from its last event to being over before its chat counts as busy again."""
HERE_S = 5.0
"""How long a run that has ended, and that the database has, is kept in memory too."""


class RunRegistry:
    def __init__(self, *, retain_seconds: float = 600.0, keepalive_seconds: float = 15.0,
                 stop_seconds: float = 30.0, records: RunRecords | None = None, most_at_once: int | None = None,
                 kept_for_person: int = 0) -> None:
        """`most_at_once`: the runs a person may have going, on all servers together. `kept_for_person`: those of them
        that a run started by an agent never takes."""
        self.retain_seconds = retain_seconds
        self.keepalive_seconds = keepalive_seconds
        self.stop_seconds = stop_seconds
        self.records = records
        self.most_at_once = most_at_once
        self.kept_for_person = kept_for_person
        self._runs: dict[RunKey, Run] = {}
        self._took: dict[tuple[str, str], deque[float]] = defaultdict(partial(deque, maxlen=USUAL_OF))
        """How long the last answered questions of each agent and depth took, without a database that knows it."""
        self._stop_by: float | None = None
        self._stopping: asyncio.Task[None] | None = None
        self.on_done: list[Callable[[Run], Awaitable[object]]] = []
        """Each called once a run has ended (the thread's queue starts its next question here)."""

    async def get(self, key: RunKey) -> Run | RunRecord | None:
        """The run, here or as the database has it, while its events are kept."""
        self._prune()
        if (here := self._runs.get(key)) is not None and not here.handed_over:
            return here
        found = await self.records.find(*key) if self.records is not None else None
        return found if found is not None and found.replays else None

    async def running(self, thread: str) -> Run | RunRecord | None:
        """The run going on this stored thread, if any."""
        await self._let_end(thread)
        if (here := self._running_here(thread)) is not None or self.records is None:
            return here
        latest = await self.records.latest(thread)
        return latest if latest is not None and latest.outcome is None else None

    async def latest(self, thread: str) -> Run | RunRecord | None:
        """The thread's run that started last, while it is kept."""
        self._prune()
        if self.records is not None and self._running_here(thread) is None:
            return await self.records.latest(thread)
        return next((r for k, r in reversed(self._runs.items()) if k[0] == thread), None)

    async def latest_of(self, threads: Sequence[str]) -> dict[str, Run | RunRecord]:
        """`latest` of several threads at once."""
        found: dict[str, Run | RunRecord] = dict(await self.records.latest_of(threads)) if self.records else {}
        wanted = set(threads)
        return found | {r.key[0]: r for r in self._runs.values() if r.key[0] in wanted and not r.handed_over
                        and (self.records is None or not r.done)}

    async def given_up(self, thread: str) -> None:
        """Nobody answers any more what the thread's last run waits with."""
        for run in self._runs.values():
            if run.key[0] == thread and run.outcome == "waiting":
                run.outcome = "cancelled"
        if self.records is not None:
            await self.records.given_up(thread)

    async def seen(self, run: Run | RunRecord) -> list[BaseEvent]:
        """The run's events so far."""
        if isinstance(run, Run):
            return list(run.events)
        assert self.records is not None
        return [from_kept(event) for event in await self.records.events(*run.key)]

    async def say(self, run: Run, event: BaseEvent) -> None:
        """Put an event of the server's own into a run, unless it has ended."""
        if run.outcome is None and not run.handed_over:
            await self._add(run, event)

    async def forget(self, thread: str) -> None:
        """The chat is deleted, its runs with it."""
        for key in [k for k, r in self._runs.items() if k[0] == thread and r.done]:
            del self._runs[key]
        if self.records is not None:
            await self.records.forget(thread)

    async def usual(self, agent: str, depth: str | None) -> float | None:
        """How many seconds such questions to this agent mostly take; None while too few were answered."""
        if self.records is not None:
            return await self.records.usual(agent, depth)
        took = self._took[agent, depth or NORMAL]
        return statistics.median(took) if len(took) >= USUAL_FROM else None

    def here(self) -> list[Run]:
        """The runs this server works on."""
        return [r for r in self._runs.values() if not r.done]

    async def _let_end(self, thread: str) -> None:
        """Whoever has seen a run's end finds the chat free, though the run has a little left to do after it."""
        if (run := self._running_here(thread)) is not None and run.outcome is not None:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(ENDING_S), run.changed:
                    await run.changed.wait_for(lambda: run.done)

    def _running_here(self, thread: str) -> Run | None:
        return next((r for k, r in self._runs.items() if k[0] == thread and not r.done), None)

    async def start(self, key: RunKey, events: AsyncIterator[BaseEvent], *, agent: str = "",
                    leaving: Callable[[], list[Letter]] = nobody, hand_over: Callable[[], Awaitable[None]] = nothing,
                    person: dict[str, Any] | None = None, request: dict[str, Any] | None = None,
                    before: Sequence[BaseEvent] | None = None, limited: bool = True, by_agent: bool = False) -> Run:
        """Run `events` to the end as a task of its own; one run at a time per thread. `person` and `request` are what
        another server needs to go on with it. `before`: the events of a run this server has taken over.
        `limited`: refused when its person has `most_at_once` going, or `by_agent`, fewer (`kept_for_person`)."""
        self._prune()
        await self._let_end(key[0])
        self._refuse_when_stopping()
        if (going := self._running_here(key[0])) is not None:
            raise RunBusyError(going)
        if before is None and key in self._runs:
            raise id_used()
        most = self.most_at_once if limited and before is None else None
        if most is not None and by_agent:
            most -= self.kept_for_person
        if most is not None and self.records is None and self._going(key[0]) >= most:
            raise RunsFullError(most)
        if before is None and self.records is not None:
            try:
                in_the_way = await self.records.begin(RunRecord(*key, agent, person or {}, request or {}), most=most)
            except TooManyRunsError as exc:
                raise RunsFullError(most or 0) from exc
            if in_the_way is not None:
                raise id_used() if in_the_way.run_id == key[1] else RunBusyError(in_the_way)
            if self.stopping:
                await self.records.end(*key, "cancelled")
                self._refuse_when_stopping()
        run = Run(key=key, agent=agent, leaving=leaving, hand_over=hand_over, events=list(before or ()),
                  person=person or {}, request=request or {})
        self._runs.pop(key, None)
        self._runs[key] = run
        # a run that an agent's tool starts is no part of that agent's run, and only linked to it
        run.task = asyncio.create_task(self._drive(run, events), context=apart())
        return run

    def _going(self, thread: str) -> int:
        """The runs of the person of this chat that work here."""
        return sum(owner_of(run.key[0]) == owner_of(thread) for run in self.here() if run.outcome is None)

    def _refuse_when_stopping(self) -> None:
        if self.stopping:
            raise Refused(503, "server.stopping", "the server is restarting; try again shortly",
                          retry_after=int(self.stop_seconds) or 1)

    async def _drive(self, run: Run, events: AsyncIterator[BaseEvent]) -> None:
        writing = asyncio.create_task(self._write(run)) if self.records is not None else None
        try:
            async for event in events:
                if event.type in LAST:
                    failed = event.type == EventType.RUN_ERROR
                    await self._end(run, "failed" if failed else "waiting" if run.waits else "finished", event)
                    continue
                run.waits = run.waits or (isinstance(event, CustomEvent) and event.name == INTERRUPT)
                await self._add(run, event)
            await self._end(run, "waiting" if run.waits else "finished")
        except asyncio.CancelledError:
            if not run.handed_over:
                code, words = ("server.stopping", "the server is restarting; ask again shortly") if self.stopping else (
                    "run.cancelled", "the run was cancelled")
                await self._end(run, "cancelled", RunErrorEvent(type=EventType.RUN_ERROR, message=words, code=code))
        except Exception as exc:  # the stream must end with an error event, whatever went wrong
            await self._end(run, "failed", run_failed(exc))
        finally:
            await asyncio.shield(self._close(run, writing))

    async def _end(self, run: Run, outcome: Outcome, *last: BaseEvent) -> None:
        if run.outcome is not None:  # its end is out already
            return
        run.outcome = outcome
        run.unread = run.leaving()
        await self._add(run, *(as_custom(Event(type="steer.unread", agent=run.agent or None, data={
            "id": letter.id, "text": letter.text, "why": outcome})) for letter in run.unread), *last)

    async def _close(self, run: Run, writing: asyncio.Task[None] | None) -> None:
        if writing is not None:
            run.over = True
            run.to_write.set()
            await writing
        await run.close()
        if run.outcome == "finished" and self.records is None:
            props = run.request.get("forwardedProps") or {}
            self._took[run.agent, props.get("depth") or NORMAL].append(time.monotonic() - run.began)
        for tell in self.on_done if not run.handed_over else ():
            await tell(run)

    async def _add(self, run: Run, *events: BaseEvent) -> None:
        if self.records is None:
            await run.add(*events)
            return
        run.unwritten.extend(events)
        run.to_write.set()

    async def _write(self, run: Run) -> None:
        """Bring the run's events into the database, all that came meanwhile at once, and only then show them."""
        while True:
            await run.to_write.wait()
            run.to_write.clear()
            while run.unwritten or (run.outcome is not None and not run.recorded):
                events, outcome = list(run.unwritten), run.outcome
                if not await self._written(run, events, outcome):
                    run.handed_over = True
                    if run.task is not None and run.outcome is None:
                        run.task.cancel()
                    return
                del run.unwritten[:len(events)]
                await run.add(*events)
                if outcome is not None:
                    break
            if run.over:
                return

    async def _written(self, run: Run, events: list[BaseEvent], outcome: Outcome | None) -> bool:
        """False when another server has the run. A database that stays away does not stop the run: who follows it here
        sees it to its end, and the end is written down later (`record_ends`)."""
        assert self.records is not None
        for _ in range(STORE_TRIES if run.stored else 0):
            try:
                kept = await self.records.add(*run.key, len(run.events) + 1, [as_kept(e) for e in events], outcome)
            except StorageError as exc:
                log.warning("events of a run can't be kept: %s", exc)
                await asyncio.sleep(LOOK_S)
                continue
            run.recorded = outcome is not None
            return kept
        run.stored = False
        return True

    async def record_ends(self) -> None:
        """Write down how runs ended whose end the database did not take."""
        for run in list(self._runs.values()):
            if self.records is not None and run.done and not run.recorded and run.outcome and not run.handed_over:
                await self.records.end(*run.key, run.outcome)
                run.recorded = True

    def lose(self, run: Run) -> None:
        """Another server has the run by now: stop it here, without an end."""
        run.handed_over = True
        if run.task is not None:
            run.task.cancel()

    async def still_ours(self, run: Run) -> bool:
        """Whether this server has the run, asked before a write: it may have been silent for so long that another one
        has taken it. Where it has, no other takes it for the next `lost_after` seconds."""
        if self.records is not None and not run.handed_over and not await self.records.claim(*run.key):
            self.lose(run)
        return not run.handed_over

    async def cancel(self, key: RunKey) -> bool:
        """Stop a run; False when it is over, or ending already."""
        run = self._runs.get(key)
        if run is None or run.outcome is not None or run.task is None:
            return False
        run.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await run.task
        return run.outcome == "cancelled"

    @property
    def stopping(self) -> bool:
        return self._stop_by is not None

    def drain(self) -> None:
        """The server is stopping: no new runs; those going have `stop_seconds` to end. Counted from here and not from
        the web server's shutdown, which waits for the streams to close and then cuts them: a client would never hear
        how its run ended. May be called from a signal's handler."""
        if self._stop_by is not None:
            return
        self._stop_by = time.monotonic() + self.stop_seconds
        with contextlib.suppress(RuntimeError):  # no loop runs here: then there are no runs either
            loop = asyncio.get_running_loop()
            loop.call_soon_threadsafe(self._stop_later)

    def _stop_later(self) -> None:
        self._stopping = asyncio.create_task(self.stop())

    async def stop(self) -> None:
        """Wait for the runs going, for what is left of `stop_seconds`, then stop those that still work. With a database
        another server goes on with them at once."""
        self.drain()
        going = [r.task for r in self._runs.values() if r.task is not None and not r.task.done()]
        if going:
            await asyncio.wait(going, timeout=max((self._stop_by or 0.0) - time.monotonic(), 0.0))
        late = [r for r in self._runs.values() if r.task is not None and not r.task.done()]
        for run in late:
            if self.records is not None and run.outcome is None:
                run.handed_over = True
                try:
                    await run.hand_over()
                except StorageError as exc:
                    log.warning("a run was handed over as last saved: %s", exc)
            if run.task is not None:
                run.task.cancel()
        await asyncio.gather(*(r.task for r in late if r.task is not None), return_exceptions=True)
        if self.records is not None and late:
            try:
                await self.records.release()
            except StorageError as exc:
                log.warning("the runs left are taken over later: %s", exc)

    async def follow(self, run: Run | RunRecord, after: int = 0, *, watching: bool = True
                     ) -> AsyncIterator[tuple[int, BaseEvent] | None]:
        """The run's events from number `after` on (numbered from 1), then live ones until it ends; `KEEPALIVE`
        when nothing happens for `keepalive_seconds`. A run that another server goes on with stops without its last
        event: the client re-attaches. `watching`: a person reads them, who then knows how it
        ended."""
        if isinstance(run, RunRecord):
            async for item in self._follow_elsewhere(run, max(after, 0)):
                yield item
            return
        async for item in self._follow_here(run, max(after, 0)):
            yield item
        run.watched = run.watched or watching

    async def _follow_here(self, run: Run, seen: int) -> AsyncIterator[tuple[int, BaseEvent] | None]:
        while True:
            async with run.changed:
                if len(run.events) <= seen and not run.done:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(run.changed.wait(), self.keepalive_seconds)
                fresh = run.events[seen:]
                ended = run.done
            for event in fresh:
                seen += 1
                yield seen, event
            if ended and seen >= len(run.events):
                return
            if not fresh:
                yield KEEPALIVE

    async def _follow_elsewhere(self, run: RunRecord, seen: int) -> AsyncIterator[tuple[int, BaseEvent] | None]:
        assert self.records is not None
        quiet = time.monotonic()
        while (now := await self.records.find(*run.key)) is not None:
            fresh = await self.records.events(*run.key, seen)
            for event in fresh:
                seen += 1
                yield seen, from_kept(event)
            if now.outcome is not None:
                return
            if fresh:
                quiet = time.monotonic()
            elif time.monotonic() - quiet >= self.keepalive_seconds:
                quiet = time.monotonic()
                yield KEEPALIVE
            await asyncio.sleep(LOOK_S)

    def _prune(self) -> None:
        now = time.monotonic()
        kept = {True: min(HERE_S, self.retain_seconds), False: self.retain_seconds}
        for key in [k for k, r in self._runs.items()
                    if r.finished_at is not None and now - r.finished_at > kept[r.recorded]]:
            del self._runs[key]
