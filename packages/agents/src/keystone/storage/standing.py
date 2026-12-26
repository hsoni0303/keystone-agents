"""Standing agents, their runs and what their people are told, and which of it is due.

Every change of one, of its run and of its news is one step: a rule is given it as it stands, with the run it has open,
while nobody else can change it. What is due is taken by one server only: taking it moves its time by a lease, so what
a server took and never finished is due again when the lease is over. An agent has at most one open run, and is not due
while it has one."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel

from keystone.core.standing import News, StandingAgent, StandingRun, TooManyError
from keystone.storage.database import counted
from keystone.storage.shared import PAGE, Place, WorkedOn, as_json, newest, one_at_a_time, paged

LEASE = timedelta(minutes=5)
KEPT = ("on", "paused")
"""The states that count for a person's limit."""
CLOCK = "schedule"
"""The cause of runs that a clock starts."""


def _places(most: int) -> int:
    """How many of the places runs of the clock may take."""
    return max(1, most - 1)


@dataclass(frozen=True)
class Change:
    agent: StandingAgent
    run: StandingRun | None = None
    """A run that starts, or the open one as it is now."""
    news: Sequence[News] = ()


Rule = Callable[[StandingAgent, StandingRun | None], Change]


class StandingStore(Protocol):
    async def add(self, agent: StandingAgent, *, most: int) -> None:
        """Keep a new one; nothing happens when there is one with its id. Raises `TooManyError` when its person has
        `most` already, not counting those that code set up (`by_code`)."""
        ...

    async def get(self, id: str) -> StandingAgent | None: ...

    async def page(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[StandingAgent]:
        """A person's, the newest first."""
        ...

    async def change(self, id: str, rule: Rule, *, most: int | None = None) -> Change | None:
        """Apply a rule to it as it stands; what the rule raises leaves all as it was. None when there is no such."""
        ...

    async def remove(self, id: str) -> None:
        """With its runs and its news."""
        ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted, and with it what was proposed in it."""
        ...

    async def take_due(self, now: datetime, *, limit: int = 20) -> list[StandingAgent]:
        """Those whose time has come, for this server to look at within the lease."""
        ...

    async def claim(self, now: datetime, *, most: int, mine: Collection[str] = ()) -> tuple[StandingRun, bool] | None:
        """A run to work on, while fewer than `most` are worked on anywhere: what happened comes before what a clock
        started, which never takes the last place (`_places`). With it, whether this try was begun before by
        a server that is gone, or by this one without its end being noted. `mine`: those this server works on."""
        ...

    async def beat(self, runs: Sequence[str]) -> None:
        """This server still works on these."""
        ...

    async def release(self) -> None:
        """This server stops: what it works on is for others, at once."""
        ...

    async def runs(self, agent: str, *, limit: int = PAGE, after: Place | None = None) -> list[StandingRun]: ...

    async def news(self, owner: str, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[News]: ...

    async def told(self, agent: str, *, limit: int) -> list[News]:
        """What one of them told last, the newest first."""
        ...

    async def seen(self, owner: str, now: datetime, ids: Sequence[str] | None = None, *, agent: str | None = None
                   ) -> int:
        """The person saw these, or all, or all of one agent; how many were new to them."""
        ...

    async def tidy(self, before: datetime) -> None:
        """Drop runs that ended, news, unanswered proposals and agents that are done from before then."""
        ...


def _too_many(most: int) -> TooManyError:
    return TooManyError(f"a person has at most {most} standing agents", fix="delete one first")


class StandingHere:
    """Standing agents kept in this process."""

    def __init__(self) -> None:
        self._agents: dict[str, StandingAgent] = {}
        self._runs: dict[str, StandingRun] = {}
        self._news: dict[str, News] = {}

    def _room(self, owner: str, most: int, but: str = "") -> None:
        if sum(a.owner == owner and a.state in KEPT and a.id != but and not a.by_code
               for a in self._agents.values()) >= most:
            raise _too_many(most)

    def _open(self, agent: str) -> StandingRun | None:
        return next((r for r in self._runs.values() if r.agent == agent and r.ended_at is None), None)

    async def add(self, agent: StandingAgent, *, most: int) -> None:
        if agent.state in KEPT and not agent.by_code:
            self._room(agent.owner, most)
        self._agents.setdefault(agent.id, agent)

    async def get(self, id: str) -> StandingAgent | None:
        return self._agents.get(id)

    async def page(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[StandingAgent]:
        return paged((a for a in self._agents.values() if a.owner == owner), lambda a: (a.created_at, a.id), limit,
                     after)

    async def change(self, id: str, rule: Rule, *, most: int | None = None) -> Change | None:
        if (agent := self._agents.get(id)) is None:
            return None
        change = rule(agent, self._open(id))
        if most is not None and change.agent.state in KEPT and not agent.by_code:
            self._room(agent.owner, most, but=id)
        self._agents[id] = change.agent
        if change.run is not None:
            self._runs[change.run.id] = change.run
        self._news |= {n.id: n for n in change.news}
        return change

    async def remove(self, id: str) -> None:
        self._agents.pop(id, None)
        self._runs = {k: r for k, r in self._runs.items() if r.agent != id}
        self._news = {k: n for k, n in self._news.items() if n.agent != id}

    async def leave_chat(self, thread: str) -> None:
        for agent in [a for a in self._agents.values() if a.asked_in == thread and a.state == "proposed"]:
            await self.remove(agent.id)

    async def take_due(self, now: datetime, *, limit: int = 20) -> list[StandingAgent]:
        due = sorted((a for a in self._agents.values()
                      if a.next_at is not None and a.next_at <= now and self._open(a.id) is None),
                     key=lambda a: (a.next_at, a.id))[:limit]
        taken = [_taken(a, now) for a in due]
        self._agents |= {a.id: a for a in taken}
        return taken

    async def claim(self, now: datetime, *, most: int, mine: Collection[str] = ()) -> tuple[StandingRun, bool] | None:
        ready = sorted((r for r in self._runs.values()
                        if r.ended_at is None and r.id not in mine and r.ready_at <= now),
                       key=lambda r: (r.cause.kind == CLOCK, r.ready_at, r.id))
        if not ready or len(mine) >= (_places(most) if ready[0].cause.kind == CLOCK else most):
            return None
        run, again = ready[0], ready[0].working
        self._runs[run.id] = run = run if again else _begun(run, now)
        return run, again

    async def beat(self, runs: Sequence[str]) -> None:
        """Nobody else could take them."""

    async def release(self) -> None:
        """There is nobody else."""

    async def runs(self, agent: str, *, limit: int = PAGE, after: Place | None = None) -> list[StandingRun]:
        return paged((r for r in self._runs.values() if r.agent == agent), lambda r: (r.due_at, r.id), limit, after)

    async def news(self, owner: str, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[News]:
        return paged((n for n in self._news.values() if n.owner == owner and not (unseen and n.seen_at)),
                     lambda n: (n.at, n.id), limit, after)

    async def told(self, agent: str, *, limit: int) -> list[News]:
        return paged((n for n in self._news.values() if n.agent == agent), lambda n: (n.at, n.id), limit, None)

    async def seen(self, owner: str, now: datetime, ids: Sequence[str] | None = None, *, agent: str | None = None
                   ) -> int:
        new = [n for n in self._news.values() if n.owner == owner and n.seen_at is None
               and (ids is None or n.id in ids) and agent in (None, n.agent)]
        self._news |= {n.id: n.model_copy(update={"seen_at": now}) for n in new}
        return len(new)

    async def tidy(self, before: datetime) -> None:
        for agent in [a for a in self._agents.values()
                      if a.state in ("proposed", "done") and a.updated_at < before]:
            await self.remove(agent.id)
        self._runs = {k: r for k, r in self._runs.items() if r.ended_at is None or r.ended_at >= before}
        self._news = {k: n for k, n in self._news.items() if n.at >= before}


def _taken(agent: StandingAgent, now: datetime) -> StandingAgent:
    return agent.model_copy(update={"next_at": now + LEASE, "due_at": agent.due_at or agent.next_at})


def _begun(run: StandingRun, now: datetime) -> StandingRun:
    return run.model_copy(update={"tries": run.tries + 1, "started_at": now})


# ruff: noqa: S608 - the only text put into these queries is this file's own


class LastingStanding(WorkedOn):
    async def _room(self, conn: Any, owner: str, most: int, but: str = "") -> None:
        await one_at_a_time(conn, "keystone_standing", owner)
        if await counted(conn, "keystone_standing WHERE owner = %s AND id <> %s AND state = ANY(%s) "
                               "AND coalesce(body ->> 'by_code', 'false') = 'false'",
                         (owner, but, list(KEPT))) >= most:
            raise _too_many(most)

    async def add(self, agent: StandingAgent, *, most: int) -> None:
        async with self.storage.connection() as conn, conn.transaction():
            if agent.state in KEPT and not agent.by_code:
                await self._room(conn, agent.owner, most)
            await conn.execute(
                "INSERT INTO keystone_standing (id, owner, created_at, state, next_at, asked_in, updated_at, body) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (agent.id, agent.owner, agent.created_at, *_kept(agent)))

    async def get(self, id: str) -> StandingAgent | None:
        return await self.storage.record(StandingAgent, "SELECT body FROM keystone_standing WHERE id = %s", (id,))

    async def page(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[StandingAgent]:
        return await self._page(StandingAgent, "keystone_standing WHERE owner = %s", owner, "created_at", limit, after)

    async def change(self, id: str, rule: Rule, *, most: int | None = None) -> Change | None:
        async with self.storage.connection() as conn, conn.transaction():
            row = await (await conn.execute("SELECT body FROM keystone_standing WHERE id = %s FOR UPDATE",
                                            (id,))).fetchone()
            if row is None:
                return None
            agent = StandingAgent.model_validate(row["body"])
            row = await (await conn.execute("SELECT body FROM keystone_standing_run WHERE agent = %s "
                                            "AND ended_at IS NULL FOR UPDATE", (id,))).fetchone()
            change = rule(agent, StandingRun.model_validate(row["body"]) if row else None)
            if most is not None and change.agent.state in KEPT and not agent.by_code:
                await self._room(conn, agent.owner, most, but=id)
            await _write(conn, change.agent)
            if (run := change.run) is not None:
                await conn.execute(
                    "INSERT INTO keystone_standing_run (id, agent, due_at, ready_at, ended_at, body) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET server = NULL, "
                    "ready_at = excluded.ready_at, ended_at = excluded.ended_at, body = excluded.body",
                    (run.id, id, run.due_at, run.ready_at, run.ended_at, as_json(run)))
            for news in change.news:
                await conn.execute("INSERT INTO keystone_standing_news (id, owner, agent, at, body) "
                                   "VALUES (%s, %s, %s, %s, %s)", (news.id, news.owner, id, news.at, as_json(news)))
            return change

    async def remove(self, id: str) -> None:
        await self.storage.do("DELETE FROM keystone_standing WHERE id = %s", (id,))

    async def leave_chat(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_standing WHERE asked_in = %s AND state = 'proposed'", (thread,))

    async def take_due(self, now: datetime, *, limit: int = 20) -> list[StandingAgent]:
        async with self.storage.connection() as conn, conn.transaction():
            rows = await (await conn.execute(
                "SELECT body FROM keystone_standing s WHERE next_at <= %s AND NOT EXISTS (SELECT 1 FROM "
                "keystone_standing_run r WHERE r.agent = s.id AND r.ended_at IS NULL) "
                "ORDER BY next_at, id LIMIT %s FOR UPDATE OF s SKIP LOCKED", (now, limit))).fetchall()
            taken = [_taken(StandingAgent.model_validate(row["body"]), now) for row in rows]
            for agent in taken:
                await _write(conn, agent)
        return taken

    async def claim(self, now: datetime, *, most: int, mine: Collection[str] = ()) -> tuple[StandingRun, bool] | None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_standing_run")
            by_clock = f"(body::jsonb #>> '{{cause,kind}}' = '{CLOCK}')"
            there = "beat_at > now() - make_interval(secs => %(lost)s)"
            row = await (await conn.execute(
                "SELECT id, server, body FROM keystone_standing_run WHERE ended_at IS NULL AND ready_at <= %(now)s "
                f"AND (server IS NULL OR NOT {there}) AND id <> ALL(%(mine)s) "
                "AND (SELECT count(*) FROM keystone_standing_run WHERE ended_at IS NULL AND server IS NOT NULL "
                f"AND {there}) < CASE WHEN {by_clock} THEN %(places)s ELSE %(most)s END "
                f"ORDER BY {by_clock}, ready_at, id LIMIT 1 FOR UPDATE",
                {"now": now, "most": most, "places": _places(most), "lost": self.lost_after,
                 "mine": list(mine)})).fetchone()
            if row is None:
                return None
            run, again = StandingRun.model_validate(row["body"]), row["server"] is not None
            run = run if again else _begun(run, now)
            await conn.execute("UPDATE keystone_standing_run SET server = %s, beat_at = now(), body = %s "
                               "WHERE id = %s", (self.server, as_json(run), run.id))
        return run, again

    async def beat(self, runs: Sequence[str]) -> None:
        await self.storage.do("UPDATE keystone_standing_run SET beat_at = now() WHERE server = %s AND id = ANY(%s)",
                              (self.server, list(runs)))

    async def release(self) -> None:
        await self.storage.do("UPDATE keystone_standing_run SET beat_at = '-infinity' WHERE server = %s "
                              "AND ended_at IS NULL", (self.server,))

    async def runs(self, agent: str, *, limit: int = PAGE, after: Place | None = None) -> list[StandingRun]:
        return await self._page(StandingRun, "keystone_standing_run WHERE agent = %s", agent, "due_at", limit, after)

    async def news(self, owner: str, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[News]:
        new = " AND seen_at IS NULL" if unseen else ""
        return await self._page(News, f"keystone_standing_news WHERE owner = %s{new}", owner, "at", limit, after)

    async def told(self, agent: str, *, limit: int) -> list[News]:
        return await self._page(News, "keystone_standing_news WHERE agent = %s", agent, "at", limit, None)

    async def seen(self, owner: str, now: datetime, ids: Sequence[str] | None = None, *, agent: str | None = None
                   ) -> int:
        return await self.storage.do(
            "UPDATE keystone_standing_news SET seen_at = %(now)s, "
            "body = (body::jsonb || jsonb_build_object('seen_at', %(text)s::text))::json "
            "WHERE owner = %(owner)s AND seen_at IS NULL AND (%(ids)s::text[] IS NULL OR id = ANY(%(ids)s)) "
            "AND (%(agent)s::text IS NULL OR agent = %(agent)s)",
            {"now": now, "text": now.isoformat(), "owner": owner, "ids": None if ids is None else list(ids),
             "agent": agent})

    async def tidy(self, before: datetime) -> None:
        for query in ("DELETE FROM keystone_standing WHERE state IN ('proposed', 'done') AND updated_at < %s",
                      "DELETE FROM keystone_standing_run WHERE ended_at < %s",
                      "DELETE FROM keystone_standing_news WHERE at < %s"):
            await self.storage.do(query, (before,))

    async def _page[T: BaseModel](
            self, kind: type[T], where: str, whose: str, by: str, limit: int, after: Place | None) -> list[T]:
        page, place = newest(by, limit, after)
        return await self.storage.records(kind, f"SELECT body FROM {where}{page}", (whose, *place))


def _kept(agent: StandingAgent) -> tuple[Any, ...]:
    return agent.state, agent.next_at, agent.asked_in, agent.updated_at, as_json(agent)


async def _write(conn: Any, agent: StandingAgent) -> None:
    await conn.execute("UPDATE keystone_standing SET (state, next_at, asked_in, updated_at, body) = "
                       "(%s, %s, %s, %s, %s) WHERE id = %s", (*_kept(agent), agent.id))
