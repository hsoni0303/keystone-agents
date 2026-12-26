"""`GET /did`: what was done for the person, and why, in one list, the newest first: runs of their standing agents,
those that stopped, chats that agents opened, and what was remembered. It is put together from what is kept anyway, so
it can't say anything else than the places these things live in."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, NamedTuple

from fastapi import FastAPI, Query

from keystone.core.principal import Principal, public_thread
from keystone.core.standing import StandingAgent, StandingRun
from keystone.core.words import phrase
from keystone.memory import Item
from keystone.memory.shelf import places
from keystone.own_agents.book import OWN_PLACE
from keystone.server.auth import Person
from keystone.server.capabilities import CHANNELS, MEMORY, STANDING, features_on
from keystone.server.chats import Chats
from keystone.server.paging import Paged, cursor, place
from keystone.storage.shared import Place

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.channels import Channels
    from keystone.standing import Standing

Kind = Literal["run", "paused", "chat", "remembered"]
ASKED = 200
"""Characters of what the person had asked when an agent opened a chat."""
NOTHING_NEW = phrase("Looked {n} times, nothing new")
WORTH = ("profile", "notebook", "meanings")
"""The kinds of memory whose lines somebody decided to keep. Every question stands in `past_chats`."""


class Entry(NamedTuple):
    place: Place
    said: dict[str, Any]


class Read(NamedTuple):
    """One page of one source."""

    entries: list[Entry]
    down_to: Place | None = None
    """How far it was read, where there may be more: what other sources have from before that is for the next page."""


Source = Callable[[Principal, int, Place | None], Awaitable[Read]]


def _page[T](found: list[T], limit: int, at: Callable[[T], Place], said: Callable[[T], dict[str, Any] | None]) -> Read:
    entries = [Entry(at(one), {**about, "at": at(one)[0]}) for one in found if (about := said(one)) is not None]
    return Read(entries, at(found[-1]) if len(found) == limit else None)


def merged(reads: list[Read], limit: int) -> tuple[list[Entry], Place | None]:
    """One page out of a page of each, and where it ended; None when nothing comes after it."""
    floor = max((r.down_to for r in reads if r.down_to is not None), default=None)
    every = sorted((e for r in reads for e in r.entries if floor is None or e.place >= floor), reverse=True,
                   key=lambda e: e.place)
    if len(every) > limit:
        return every[:limit], every[limit - 1].place
    return every, floor


def folded(entries: list[Entry], words: Callable[[int], str]) -> list[dict[str, Any]]:
    """Runs of one standing agent that had nothing to tell, one after the other, are one line with how many."""
    lines: list[dict[str, Any]] = []
    for _, said in entries:
        last = lines[-1] if lines else {}
        if said.get("quiet") and last.get("quiet") and last["standing"] == said["standing"]:
            last |= {"quiet": last["quiet"] + 1, "since": said["at"], "words": words(last["quiet"] + 1)}
        else:
            lines.append(dict(said))
    return lines


def did_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    standing: Standing = keystone.services["standing"]
    channels: Channels = keystone.services["channels"]
    memory, display = keystone.memory, keystone.display

    def ran(agent: StandingAgent, run: StandingRun) -> dict[str, Any] | None:
        if run.ended_at is None:
            return None
        return {"kind": "run", "id": run.id, "title": agent.name, "because": run.cause.words, "outcome": run.outcome,
                "told": run.told, "quiet": int(run.outcome == "finished" and not run.told), "standing": agent.id,
                "moved": [m.words(display) for m in run.moved], "error": run.error, "thread_id": run.chat,
                "run_id": run.run_id}

    def runs_of(agent: StandingAgent) -> Source:
        async def read(person: Principal, limit: int, after: Place | None) -> Read:
            return _page(await standing.runs(person, agent.id, limit=limit, after=after), limit,
                         lambda r: (r.due_at, r.id), lambda r: ran(agent, r))

        return read

    async def stopped(person: Principal, limit: int, after: Place | None) -> Read:
        return _page(await standing.news(person, limit=limit, after=after), limit, lambda n: (n.at, n.id), lambda n: {
            "kind": "paused", "id": n.id, "title": n.name, "because": n.text, "standing": n.agent, "thread_id": n.chat
            } if n.kind == "paused" else None)

    async def opened(person: Principal, limit: int, after: Place | None) -> Read:
        found = await (await channels.store()).chats(person.hashed_id(), by_agent=True, limit=limit, after=after)
        there = await asyncio.gather(*(chats.store.get(p.thread) for p in found))
        private = await asyncio.gather(*(memory.incognito(person, p.asked_in or p.thread) for p in found))
        titles = {p.thread: c.title for p, c, hidden in zip(found, there, private, strict=True) if c and not hidden}
        return _page(found, limit, lambda p: (p.created_at, p.thread), lambda p: {
            "kind": "chat", "id": public_thread(p.thread), "title": titles[p.thread],
            "because": p.said[0][:ASKED] if p.said else "",
            "thread_id": public_thread(p.thread), "asked_in": public_thread(p.asked_in) if p.asked_in else None,
            } if p.thread in titles else None)

    async def remembered(person: Principal, limit: int, after: Place | None) -> Read:
        owner = person.hashed_id()
        where = [(p, k) for p in await places(memory.shelf(owner, WORTH[0]).store, owner) for k in WORTH
                 if k in memory.kinds]
        found = await asyncio.gather(*(memory.within(p).items(person, k) for p, k in where))

        def at(item: Item) -> Place:
            return datetime.fromisoformat(item.changed_at or item.at), item.id

        def whose(kept: str) -> dict[str, str | None]:
            own = kept.startswith(OWN_PLACE)
            return {"binder": None if own else kept or None, "own_agent": kept.removeprefix(OWN_PLACE) if own else None}

        return Read([Entry(at(item), {
            "kind": "remembered", "id": item.id, "title": item.title, "text": item.text, "because": item.source,
            "of": kind, **whose(where_from), "before": item.before, "thread_id": item.chat, "at": at(item)[0]})
            for (where_from, kind), items in zip(where, found, strict=True) for item in items
            if after is None or at(item) < after])

    @app.get("/did")
    async def did(person: Person, page: Paged, kinds: Annotated[list[Kind] | None, Query()] = None) -> dict[str, Any]:
        """`because`: the reason as code knows it. Of a run it is what its trigger saw, of a remembered line who put
        it there."""
        await keystone.refresh()
        on, after = features_on(keystone, app.state.config, person), place(page.after) if page.after else None
        wanted: set[str] = set(kinds or ("run", "paused", "chat", "remembered"))
        sources: list[Source] = []
        if STANDING in on and "run" in wanted:
            sources += [runs_of(a) for a in await standing.every(person)]
        sources += [stopped] if STANDING in on and "paused" in wanted else []
        sources += [opened] if CHANNELS in on and "chat" in wanted else []
        sources += [remembered] if MEMORY in on and "remembered" in wanted else []
        entries, end = merged(await asyncio.gather(*(read(person, page.size, after) for read in sources)), page.size)
        return {"did": folded(entries, lambda n: display.say(NOTHING_NEW, n=n)), "next": cursor(*end) if end else None}
