"""`GET /activity`: what was done for the person since they last looked, what goes on now, what comes next and what
waits for them, in one answer: a page for whoever comes back. Nothing is kept for it: each entry is read where it
lives."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from pydantic import AwareDatetime

from keystone.channels import Channels
from keystone.core.principal import Principal
from keystone.core.results import utcnow
from keystone.core.standing import StandingAgent, StandingError, StandingRun
from keystone.server.auth import Person
from keystone.server.capabilities import STANDING, features_on
from keystone.server.chats import Chats
from keystone.server.waiting import Waits
from keystone.standing import Standing

if TYPE_CHECKING:
    from keystone.agents import Keystone

LOOKS_BACK = timedelta(days=1)
"""How far, when the person's app does not say since when."""
MOST_RUNS = 50
"""Runs looked at of each standing agent, the newest first."""


def activity_routes(app: FastAPI, keystone: Keystone, chats: Chats,
                    waits: Callable[[Principal], Awaitable[list[Waits]]]) -> None:
    standing: Standing = keystone.services["standing"]
    channels: Channels = keystone.services["channels"]

    def ran(agent: StandingAgent, run: StandingRun) -> dict[str, Any]:
        display = keystone.display
        return {"kind": "standing", "id": run.id, "title": agent.name, "at": run.ended_at or run.started_at,
                "outcome": run.outcome, "because": run.cause.words, "told": run.told, "why": run.why,
                "moved": [m.words(display) for m in run.moved], "error": run.error, "standing": agent.id,
                "thread_id": run.chat, "run_id": run.run_id}

    def planned(agent: StandingAgent) -> dict[str, Any]:
        try:
            when = standing.trigger(agent).words(keystone.display)
        except StandingError:
            when = None
        return {"kind": "standing", "standing": agent.id, "title": agent.name, "at": agent.next_at, "when": when}

    async def by_themselves(person: Principal, since: datetime) -> dict[str, list[dict[str, Any]]]:
        """What standing agents did, do and will do."""
        agents = await standing.every(person)
        found = await asyncio.gather(*(standing.runs(person, a.id, limit=MOST_RUNS) for a in agents))
        runs = [(a, r) for a, theirs in zip(agents, found, strict=True) for r in theirs]
        return {"done": [ran(a, r) for a, r in runs if r.ended_at is not None and r.ended_at >= since],
                "working": [ran(a, r) for a, r in runs if r.working],
                "coming": [planned(a) for a in agents if a.state == "on" and a.next_at is not None]}

    async def in_threads(person: Principal, since: datetime) -> dict[str, list[dict[str, Any]]]:
        """What agents work on in chats that they opened themselves."""
        recent = [(c, s) for c, s in await chats.recent(person) if s.status is not None and
                  (s.status == "working" or s.updated_at >= since)]
        store = await channels.store()
        placed = await asyncio.gather(*(store.placed(c.thread) for c, _ in recent))
        found: dict[str, list[dict[str, Any]]] = {"done": [], "working": []}
        for (_, summary), place in zip(recent, placed, strict=True):
            if place is not None and place.by_agent:
                found["working" if summary.status == "working" else "done"].append({
                    "kind": "chat", "id": summary.id, "title": summary.title, "at": summary.updated_at,
                    "outcome": None if summary.status == "working" else summary.status, "agent": summary.agent,
                    "thread_id": summary.id, "run_id": summary.run_id})
        return found

    @app.get("/activity")
    async def activity(person: Person, since: AwareDatetime | None = None) -> dict[str, Any]:
        """`since`: when the person last looked, which their app knows (default: a day ago). `done` and `working` have
        the newest first, `coming` what is next."""
        await keystone.refresh()
        now, since = utcnow(), since or utcnow() - LOOKS_BACK
        on = STANDING in features_on(keystone, app.state.config, person)
        parts = [in_threads(person, since), *([by_themselves(person, since)] if on else [])]
        found, waiting = await asyncio.gather(asyncio.gather(*parts), waits(person))
        every = {name: [entry for part in found for entry in part.get(name, [])]
                 for name in ("done", "working", "coming")}
        return {"since": since, "now": now, "waiting": waiting,
                "coming": sorted(every["coming"], key=lambda e: e["at"]),
                **{name: sorted(every[name], key=lambda e: e["at"], reverse=True) for name in ("done", "working")}}
