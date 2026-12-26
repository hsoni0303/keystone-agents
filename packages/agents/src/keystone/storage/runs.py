"""The record of every run in the database: who asked what, its events as they happened, and how it ended.

A run belongs to the server that works on it, which says every few seconds that it is still there (`beat`). When a
server stops, or is silent for `lost_after` seconds, another one takes its runs (`adopt`). From then on the first
server's writes are refused, so a run never has two servers writing its events."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextvars import Context
from dataclasses import dataclass
from typing import Any

from keystone.core.depth import NORMAL
from keystone.core.errors import KeystoneError
from keystone.core.principal import owner_of
from keystone.storage.database import Storage, counted
from keystone.storage.shared import WorkedOn, as_json, one_at_a_time


class TooManyRunsError(KeystoneError):
    """The person has as many runs going as they may have."""

    code = "run.too_many"


@dataclass(frozen=True)
class RunRecord:
    thread: str
    """The chat as it is stored: under its person's hashed id."""
    run_id: str
    agent: str
    person: dict[str, Any]
    request: dict[str, Any]
    outcome: str | None = None
    """How it ended; None while it works."""
    tries: int = 1
    """How many servers have worked on it."""
    replays: bool = True
    """Its events are still kept."""

    @property
    def key(self) -> tuple[str, str]:
        return self.thread, self.run_id


# ruff: noqa: S608 - the only text put into these queries is COLUMNS, IN_TURN and `_one`'s own conditions
COLUMNS = "thread, run_id, agent, person, request, outcome, tries, replays"
IN_TURN = ("(thread, run_id) IN (SELECT thread, run_id FROM keystone_run WHERE server = %s AND outcome IS NULL "
           "ORDER BY thread, run_id FOR NO KEY UPDATE)")
"""The runs that work on this server. Whoever locks several takes them in this order, so that no two wait for each
other."""
END = ("UPDATE keystone_run SET outcome = %s, ended_at = now() WHERE thread = %s AND run_id = %s AND server = %s "
       "AND outcome IS NULL")


KEEP = """WITH mine AS (SELECT thread, run_id FROM keystone_run WHERE server = %s AND (thread, run_id) IN
    (SELECT * FROM unnest(%s::text[], %s::text[])) ORDER BY thread, run_id FOR SHARE),
kept AS (INSERT INTO keystone_run_event (thread, run_id, n, event)
    SELECT thread, run_id, n, event::json FROM unnest(%s::text[], %s::text[], %s::int[], %s::text[])
    AS came (thread, run_id, n, event) JOIN mine USING (thread, run_id) ON CONFLICT DO NOTHING)
SELECT thread, run_id FROM mine"""
"""Keep events of runs that are still this server's, once each, however often they come; which runs those are."""
USUAL_OF, USUAL_FROM = 30, 5
"""Of how many runs the usual time is taken, and from how many on there is one."""
GATHER_SECONDS = 0.02
"""Between two writings: what all runs say meanwhile is written down together."""


@dataclass
class _Said:
    """Events of one run that wait to be kept."""

    key: tuple[str, str]
    first: int
    events: Sequence[str]
    outcome: str | None
    kept: asyncio.Future[bool]


class RunRecords(WorkedOn):
    def __init__(self, storage: Storage, *, lost_after: float = 30.0) -> None:
        super().__init__(storage, lost_after=lost_after)
        self._said: list[_Said] = []
        self._writing: asyncio.Task[None] | None = None

    async def begin(self, run: RunRecord, *, most: int | None = None) -> RunRecord | None:
        """Record a run that starts. Returns the run in its way: one with the same id, or one that works on the same
        chat; None when there was none. `most`: how many its person may have at once, on all servers together."""
        async with self.storage.connection() as conn, conn.transaction():
            if most is not None:
                await one_at_a_time(conn, "keystone_run", owner_of(run.thread) or "")
            made = await (await conn.execute(
                "INSERT INTO keystone_run (thread, run_id, agent, person, request, server) VALUES (%s, %s, %s, %s, %s, "
                "%s) ON CONFLICT DO NOTHING RETURNING run_id",
                (run.thread, run.run_id, run.agent, as_json(run.person), as_json(run.request), self.server))).fetchone()
            if made:
                if most is not None and await self._going(conn, run.thread) > most:
                    raise TooManyRunsError(f"{most} runs of this person work already")
                return None
            found = await (await conn.execute(
                f"SELECT {COLUMNS} FROM keystone_run WHERE thread = %s AND (run_id = %s OR outcome IS NULL) "
                "ORDER BY run_id = %s DESC LIMIT 1", (run.thread, run.run_id, run.run_id))).fetchone()
        return RunRecord(**found) if found else await self.begin(run, most=most)

    @staticmethod
    async def _going(conn: Any, thread: str) -> int:
        """The runs of the person of this chat that work now."""
        return await counted(conn, "keystone_run WHERE outcome IS NULL AND starts_with(thread, %s)",
                             (f"{owner_of(thread)}.",))

    async def add(self, thread: str, run_id: str, first: int, events: Sequence[str], outcome: str | None = None
                  ) -> bool:
        """Keep events (as JSON), numbered from `first`, and how the run ended if these are its last: whoever sees the
        end finds the chat free. False when the run is another server's by now."""
        said = _Said((thread, run_id), first, events, outcome, asyncio.get_running_loop().create_future())
        self._said.append(said)
        if self._writing is None or self._writing.done():
            self._writing = asyncio.create_task(self._write(), context=Context())
        return await said.kept

    async def _write(self) -> None:
        """Write down what the runs say, all of it at once, as long as they say something."""
        while self._said:
            now, self._said = self._said, []
            try:
                mine = await self._keep(now)
            except Exception as exc:  # each run hears of it and decides what to do
                for said in now:
                    if not said.kept.done():
                        said.kept.set_exception(exc)
            else:
                for said in now:
                    if not said.kept.done():
                        said.kept.set_result(said.key in mine)
            await asyncio.sleep(GATHER_SECONDS)

    async def _keep(self, said: Sequence[_Said]) -> set[tuple[str, str]]:
        rows = [(*s.key, n, event) for s in said for n, event in enumerate(s.events, start=s.first)]
        threads, runs = zip(*{s.key for s in said}, strict=True)
        columns = [list(column) for column in zip(*rows, strict=True)] or [[], [], [], []]
        ended = [s for s in said if s.outcome is not None]
        async with self.storage.connection() as conn, conn.transaction():
            if not ended:
                await conn.execute("SET LOCAL synchronous_commit = off")
            found = await (await conn.execute(KEEP, (self.server, list(threads), list(runs), *columns))).fetchall()
            mine = {(row["thread"], row["run_id"]) for row in found}
            for s in ended:
                if s.key in mine:
                    await conn.execute(END, (s.outcome, *s.key, self.server))
        return mine

    async def end(self, thread: str, run_id: str, outcome: str) -> None:
        await self.storage.do(END, (outcome, thread, run_id, self.server))

    async def given_up(self, thread: str) -> None:
        """What the thread's run waited for is not answered any more."""
        await self.storage.do("UPDATE keystone_run SET outcome = 'cancelled' WHERE thread = %s AND outcome = 'waiting'",
                              (thread,))

    async def find(self, thread: str, run_id: str) -> RunRecord | None:
        return await self._one("thread = %s AND run_id = %s", (thread, run_id))

    async def latest(self, thread: str) -> RunRecord | None:
        """The chat's run that started last."""
        return await self._one("thread = %s", (thread,))

    async def latest_of(self, threads: Sequence[str]) -> dict[str, RunRecord]:
        """Each of these chats' run that started last."""
        rows = await self.storage.rows(
            f"SELECT DISTINCT ON (thread) {COLUMNS} FROM keystone_run WHERE thread = ANY(%s) "
            "ORDER BY thread, started_at DESC", (list(threads),))
        return {row["thread"]: RunRecord(**row) for row in rows}

    async def usual(self, agent: str, depth: str | None) -> float | None:
        """How many seconds this agent's questions of that depth mostly take: the middle one of the last that were
        answered. None while there are too few."""
        row = await self.storage.row(
            "SELECT count(*) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY took) AS middle FROM ("
            "SELECT extract(epoch FROM ended_at - started_at) AS took FROM keystone_run WHERE agent = %s "
            "AND outcome = 'finished' AND coalesce(request->'forwardedProps'->>'depth', %s) = %s "
            "ORDER BY ended_at DESC LIMIT %s) AS lately", (agent, NORMAL, depth or NORMAL, USUAL_OF))
        return float(row["middle"]) if row is not None and row["n"] >= USUAL_FROM else None

    async def events(self, thread: str, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        """The run's events from number `after` on, in order."""
        return [row["event"] for row in await self.storage.rows(
            "SELECT event FROM keystone_run_event WHERE thread = %s AND run_id = %s AND n > %s ORDER BY n",
            (thread, run_id, after))]

    async def beat(self) -> set[tuple[str, str]]:
        """This server still works on its runs; which those are."""
        return {(row["thread"], row["run_id"]) for row in await self.storage.rows(
            f"UPDATE keystone_run SET beat_at = now() WHERE {IN_TURN} RETURNING thread, run_id", (self.server,))}

    async def claim(self, thread: str, run_id: str) -> bool:
        """This server works on the run now; False when it is another's, or over."""
        return await self.storage.row(
            "UPDATE keystone_run SET beat_at = now() WHERE thread = %s AND run_id = %s AND server = %s "
            "AND outcome IS NULL RETURNING run_id", (thread, run_id, self.server)) is not None

    async def tidy(self, keep_seconds: float) -> None:
        """Drop the events of runs that ended longer ago. That the run was, and how it ended, stays."""
        await self.storage.do(
            "WITH old AS (UPDATE keystone_run SET replays = false WHERE replays AND outcome IS NOT NULL "
            "AND ended_at < now() - make_interval(secs => %s) RETURNING thread, run_id) "
            "DELETE FROM keystone_run_event e USING old WHERE e.thread = old.thread AND e.run_id = old.run_id",
            (keep_seconds,))

    async def release(self) -> None:
        """This server stops: its runs are for others to go on with, at once."""
        await self.storage.do(f"UPDATE keystone_run SET beat_at = '-infinity' WHERE {IN_TURN}", (self.server,))

    async def adopt(self, agents: Sequence[str]) -> list[RunRecord]:
        """The runs of these agents whose server is gone, now this server's."""
        return [RunRecord(**row) for row in await self.storage.rows(
            "WITH lost AS (SELECT thread AS t, run_id AS r FROM keystone_run WHERE outcome IS NULL "
            "AND agent = ANY(%s) AND beat_at < now() - make_interval(secs => %s) FOR UPDATE SKIP LOCKED) "
            "UPDATE keystone_run SET server = %s, beat_at = now(), tries = tries + 1 FROM lost "
            f"WHERE thread = t AND run_id = r RETURNING {COLUMNS}", (list(agents), self.lost_after, self.server))]

    async def forget(self, thread: str) -> None:
        """The chat is deleted."""
        await self.storage.do("DELETE FROM keystone_run WHERE thread = %s", (thread,))

    async def _one(self, where: str, values: tuple[Any, ...]) -> RunRecord | None:
        row = await self.storage.row(f"SELECT {COLUMNS} FROM keystone_run WHERE {where} "
                                     "ORDER BY started_at DESC LIMIT 1", values)
        return RunRecord(**row) if row else None
