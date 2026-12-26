"""The chats that agents open for people, as `keystone.channels` asks for them: this server works on them like any
other. When one ends, whoever tells its person is woken."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from keystone.channels import Channels
from keystone.channels.work import State, Talk, Work
from keystone.core.depth import DEPTH
from keystone.core.principal import Principal, public_thread
from keystone.core.run import RunContext
from keystone.core.state import BY_AGENT
from keystone.server.chat_state import stop_waiting
from keystone.server.chats import RECENT, Chats
from keystone.server.config import served_agents
from keystone.server.queue import SIGNED_OUT, ThreadQueue
from keystone.server.run import Run
from keystone.standing.book import CHAT_OF
from keystone.standing.ended import KIND
from keystone.standing.running import held_in
from keystone.storage import Chat, Placed, RunRecord

if TYPE_CHECKING:
    from keystone.agents import Keystone


async def _nobody_said(person: Principal) -> list[Any]:
    return []


class ServedThreads:
    def __init__(self, keystone: Keystone, chats: Chats, app: FastAPI) -> None:
        self.keystone, self.chats, self.app = keystone, chats, app
        self.ask = chats.ask
        self.usual = chats.runs.usual
        self.waits: Callable[[Principal], Awaitable[list[Any]]] = _nobody_said
        """What waits for a person (`keystone.server.waiting`)."""
        chats.queues.free = self._free
        chats.runs.on_done.append(self._ended)

    def may(self, person: Principal, agent: str) -> bool:
        return agent in served_agents(self.keystone, self.app.state.config)

    async def then(self, person: Principal, work: Work, text: str, *, id: str) -> None:
        await self.chats.queues.add(
            work.placed.thread, text, agent=work.agent, thread_id=work.id, principal=person, by_agent=True,
            incognito=work.incognito, depth=work.placed.depth, id=id, release=True)

    async def hand_on(self, ctx: RunContext, to: str, question: Any, *, id: str) -> str:
        assert ctx.thread_id is not None
        item, _ = await self.chats.queues.add(
            ctx.thread_id, str(question.text), agent=to, thread_id=public_thread(ctx.thread_id),
            principal=ctx.principal, incognito=ctx.incognito, depth=ctx.service(DEPTH), id=id, instead=question.id)
        return item.run_id

    async def steer(self, work: Work, text: str) -> bool:
        return await self.chats.reach.steer(work.placed.thread, text, by_agent=True)

    async def stop(self, work: Work | Talk) -> None:
        await self.chats.queues.clear(work.thread)
        if work.state == "working" and work.run_id is not None:
            await self.chats.reach.cancel((work.thread, work.run_id))
        elif work.state == "waiting":  # what it asked for is not done, whatever is answered later
            await stop_waiting(self.keystone, work.agent, work.thread)
            await self.chats.runs.given_up(work.thread)

    async def delete(self, person: Principal, work: Work | Talk) -> None:
        await self.chats.delete(person, work.id)

    async def talks(self, person: Principal, words: list[str]) -> list[Talk]:
        store, owner = self.chats.store, person.hashed_id()
        if words:
            found = [chat for chat, _ in await store.search(owner, words, RECENT)]
        else:
            found = [chat for archived in (False, True) for chat in await store.page(
                owner, archived=archived, limit=RECENT, without=CHAT_OF)]
        seen = [c for c in found if not c.id.startswith(CHAT_OF) and not await self.chats.incognito(person, c)]
        latest = await self.chats.runs.latest_of([c.thread for c in seen])
        queues = await asyncio.gather(*(self.chats.queues.store.read(c.thread) for c in seen))
        return [Talk(c, _state(run := latest.get(c.thread), ThreadQueue.of(queue)), run.key[1] if run else None)
                for c, queue in zip(seen, queues, strict=True)]

    async def set(self, talk: Talk, **changes: Any) -> None:
        await self.chats.store.change(talk.thread, **changes)

    async def stands(self, placed: Sequence[Placed]) -> list[Work]:
        threads = [p.thread for p in placed]
        latest = await self.chats.runs.latest_of(threads)
        chats = await asyncio.gather(*(self.chats.store.get(t) for t in threads))
        queues = await asyncio.gather(*(self.chats.queues.store.read(t) for t in threads))
        works = {p.thread: _work(p, chat, latest.get(p.thread), ThreadQueue.of(queue))
                 for p, chat, queue in zip(placed, chats, queues, strict=True) if chat is not None}
        for work in sorted(works.values(), key=lambda w: w.placed.created_at):  # what it waits for was opened before
            before = [works[t].state for t in work.placed.after if t in works]
            if work.state == "queued" and {"waiting", "held"}.intersection(before):
                works[work.placed.thread] = replace(work, state="held")
        return list(works.values())

    async def _free(self, thread: str) -> bool:
        placed = await (await self._channels.store()).placed(thread)
        return placed is None or all(work.over for work in await self.before(placed))

    async def before(self, placed: Placed) -> list[Work]:
        """The work whose results this piece needs."""
        store = await self._channels.store()
        found = await asyncio.gather(*(store.placed(t) for t in placed.after))
        return await self.stands([p for p in found if p is not None])

    @property
    def _channels(self) -> Channels:
        channels: Channels = self.keystone.services["channels"]
        return channels

    async def answer(self, person: Principal, work: Work | Talk) -> tuple[RunContext, dict[str, Any]]:
        return await held_in(self.keystone, work.agent, person, work.thread)

    async def waiting(self, person: Principal) -> list[dict[str, Any]]:
        return [{"what": w.what, "title": w.title} for w in await self.waits(person)]

    async def _ended(self, run: Run) -> None:
        """What came too late to be read there is asked next: nobody looks at such a chat who would ask it. And the
        person is told that it has ended."""
        placed = await (await self._channels.store()).placed(run.key[0])
        if placed is None or not placed.by_agent:
            return
        if run.unread and run.outcome == "finished" and (
                person := await self.chats.queues.again(run.person)) is not None:
            for letter in run.unread:
                await self.chats.queues.ask_unread(run.key[0], letter.id, thread_id=public_thread(run.key[0]),
                                                   principal=person, by_agent=True)
        await self.keystone.services["standing"].wake(placed.owner, KIND)


def _work(placed: Placed, chat: Chat, run: Run | RunRecord | None, queue: ThreadQueue) -> Work:
    return Work(placed, chat.id, chat.title, chat.agent, _state(run, queue), run.key[1] if run else None,
                by_agent=run is None or _asked_by_agent(run.request), incognito=chat.incognito)


def _state(run: Run | RunRecord | None, queue: ThreadQueue) -> State:
    if run is not None and run.outcome is None:
        return "working"
    if queue.items and queue.paused is None:
        return "queued"
    if queue.items and queue.paused == SIGNED_OUT:
        return "waiting"
    if run is not None and run.outcome is not None:
        found: State = run.outcome  # type: ignore[assignment]  # a record has it as text
        return found
    return "failed" if queue.items else "over"


def _asked_by_agent(request: dict[str, Any]) -> bool:
    """Whether an agent asked it, or it went on with the person's answer to what such work had asked."""
    asked = request.get("messages") or []
    resumed = request.get("resume") or (request.get("forwardedProps") or {}).get("command")
    return bool(resumed) or not asked or asked[-1].get("name") == BY_AGENT
