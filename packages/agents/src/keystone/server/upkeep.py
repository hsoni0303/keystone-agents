"""What a server with a database does beside answering: it says that it still works on its runs, takes over runs whose
server is gone and goes on with them, starts queued questions whose turn came while nobody was there, and drops the
events of old runs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

from ag_ui.core import BaseEvent, EventType, RunErrorEvent

from keystone.server.agui import open_parts
from keystone.server.queue import Queues
from keystone.server.run import Run, from_kept
from keystone.server.runs import RunRegistry
from keystone.storage import RunRecord, StorageError

log = logging.getLogger("keystone.server")
TRIES = 3
"""Servers that may work on one run: one that ends each of them ends the next one too."""

GoOn = Callable[[RunRecord, list[BaseEvent]], Awaitable[Run | None]]
"""Goes on with a run after these events; None when its person must sign in first."""


async def _ends(before: list[BaseEvent], code: str, words: str) -> AsyncIterator[BaseEvent]:
    for event in open_parts(before):
        yield event
    yield RunErrorEvent(type=EventType.RUN_ERROR, message=words, code=code)


class Upkeep:
    def __init__(self, runs: RunRegistry, queues: Queues, go_on: GoOn, agents: Sequence[str]) -> None:
        self.runs = runs
        self.queues = queues
        self.go_on = go_on
        self.agents = agents

    async def watch(self) -> None:
        """`beat` and `look`, at first at once and then three times in the time after which a server counts as gone.
        Beside each other: a sign-in that takes long must not make this server look gone."""
        if self.runs.records is not None:
            await asyncio.gather(self._often(self.beat), self._often(self.look))

    async def _often(self, work: Callable[[], Awaitable[None]]) -> None:
        assert self.runs.records is not None
        while True:
            try:
                await work()
            except StorageError as exc:
                log.warning("the server's runs could not be looked after: %s", exc)
            except Exception:
                log.exception("looking after the server's runs failed")
            await asyncio.sleep(self.runs.records.lost_after / 3)

    async def beat(self) -> None:
        """Say that this server works on its runs, and stop those it has lost."""
        records = self.runs.records
        if records is None:
            return
        working = [run for run in self.runs.here() if run.outcome is None]
        ours = await records.beat()
        for run in working:
            if run.key not in ours and run.outcome is None:
                self.runs.lose(run)

    async def look(self) -> None:
        """Go on with what nobody works on."""
        records = self.runs.records
        if records is None:
            return
        await self.runs.record_ends()
        if self.runs.stopping:
            return
        for record in await records.adopt(self.agents):
            await self._take_over(record)
        await records.tidy(self.runs.retain_seconds)
        for thread in await self.queues.store.ready():
            await self.queues.advance(thread)

    async def _take_over(self, record: RunRecord) -> None:
        assert self.runs.records is not None
        before = [from_kept(event) for event in await self.runs.records.events(*record.key)]
        log.info("going on with run %s, whose server is gone (try %d)", record.run_id, record.tries)
        ends = None
        if record.tries > TRIES:
            ends = _ends(before, "run.cut_short", "the server stopped each time this run was worked on; ask again")
        else:
            try:
                if await self.go_on(record, before) is None:
                    ends = _ends(before, "run.signed_out",
                                 "the server restarted during this run; sign in and ask again")
            except Exception as exc:
                log.error("a run could not go on", exc_info=exc)
                ends = _ends(before, "run.cut_short", "the server restarted during this run and could not finish it")
        if ends is not None:
            await self.runs.start(record.key, ends, agent=record.agent, before=before, person=record.person,
                                  request=record.request)
