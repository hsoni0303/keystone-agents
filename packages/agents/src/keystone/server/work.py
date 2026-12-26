"""The chats that agents open for people, as `keystone.channels` asks for them: this server works on them like any
other. When one ends, whoever tells its person is woken."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from keystone.channels import Channels
from keystone.channels.work import State, Work
from keystone.core.depth import DEPTH
from keystone.core.principal import Principal, public_thread
from keystone.core.run import RunContext
from keystone.core.state import BY_AGENT
from keystone.server.chat_state import stop_waiting
from keystone.server.chats import Chats
from keystone.server.config import served_agents
from keystone.server.queue import SIGNED_OUT, ThreadQueue
from keystone.server.run import Run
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

    async def stop(self, work: Work) -> None:
        await self.chats.queues.clear(work.placed.thread)
        if work.state == "working" and work.run_id is not None:
            await self.chats.reach.cancel((work.placed.thread, work.run_id))
        elif work.state == "waiting":  # what it asked for is not done, whatever is answered later
            await stop_waiting(self.keystone, work.agent, work.placed.thread)
            await self.chats.runs.given_up(work.placed.thread)

    async def delete(self, person: Principal, work: Work) -> None:
        await self.chats.delete(person, work.id)

    async def stands(self, placed: Sequence[Placed]) -> list[Work]:
        threads = [p.thread for p in placed]
        latest = await self.chats.runs.latest_of(threads)
        chats = await asyncio.gather(*(self.chats.store.get(t) for t in threads))
        queues = await asyncio.gather(*(self.chats.queues.store.read(t) for t in threads))
        return [_work(p, chat, latest.get(p.thread), ThreadQueue.of(queue))
                for p, chat, queue in zip(placed, chats, queues, strict=True) if chat is not None]

    async def answer(self, person: Principal, work: Work) -> tuple[RunContext, dict[str, Any]]:
        return await held_in(self.keystone, work.agent, person, work.placed.thread)

    async def waiting(self, person: Principal) -> list[dict[str, Any]]:
        return [{"what": w.what, "title": w.title} for w in await self.waits(person)]

    async def _ended(self, run: Run) -> None:
        """What came too late to be read there is asked next: nobody looks at such a chat who would ask it. And the
        person is told that it has ended."""
        channels: Channels = self.keystone.services["channels"]
        placed = await (await channels.store()).placed(run.key[0])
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
