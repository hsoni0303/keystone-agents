"""The chats a person has: `GET /threads` lists them a page at a time, the one last used first; one chat's messages
and what it waits for; its name, pinned or archived; and deleting it, with everything kept for it."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from ag_ui.core import RunAgentInput
from fastapi import FastAPI
from pydantic import BaseModel

from keystone.channels.rules import lasting_chat
from keystone.core.background import Background
from keystone.core.errors import NotFoundError
from keystone.core.events import Event
from keystone.core.principal import Principal, thread_key
from keystone.server.capabilities import CHAT_SEARCH, require
from keystone.server.chat_state import (
    asks_incognito,
    newest_question,
    public_chat,
    resume_answers,
    was_handed_on,
    workflows_of,
)
from keystone.server.errors import Refused, checked_text
from keystone.server.paging import Paged
from keystone.server.queue import Queues
from keystone.server.reaching import Reach
from keystone.server.run import Run, as_custom
from keystone.server.runs import RunRegistry
from keystone.server.threads import Chat as Caller
from keystone.server.titles import Titles, first_title
from keystone.standing.book import CHAT_OF
from keystone.storage import Chat, ChatStore
from keystone.storage.shared import Place

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST_TITLE = 200
RECENT = 200
"""Chats looked through for what waits or works, the last used first."""


class ChatChange(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


class ChatSummary(BaseModel):
    id: str
    title: str
    agent: str
    pinned: bool
    archived: bool
    created_at: datetime
    updated_at: datetime
    status: Literal["working", "waiting", "finished", "failed", "cancelled"] | None = None
    """What its last run does or how it ended (`waiting`: for the person), as long as that is known."""
    run_id: str | None = None
    by: str | None = None
    """Which agent worked on its last question. The chat stays the one's that got the first (`agent`)."""
    own_agent: str | None = None
    """The agent of the person's own that it belongs to."""


class Chats:
    def __init__(self, keystone: Keystone, runs: RunRegistry, queues: Queues, reach: Reach, store: ChatStore,
                 titles: Titles | None) -> None:
        self.keystone = keystone
        self.runs = runs
        self.queues = queues
        self.reach = reach
        self.store = store
        self.titles = titles
        self.on_delete: list[Callable[[str], Awaitable[object]]] = []
        """Each called with the stored thread of a chat that is deleted."""
        self.whose: Callable[[list[str]], Awaitable[dict[str, str]]] | None = None
        """Which agent of a person's own each of these chats (their stored threads) belongs to."""
        self._naming = Background()

    async def open(self, agent: str, principal: Principal, asked: RunAgentInput) -> Chat:
        """The chat a question belongs to, made if it is new; refused when the person deleted it."""
        chat = Chat(thread=thread_key(principal, asked.thread_id), owner=principal.hashed_id(), id=asked.thread_id,
                    agent=agent, incognito=asks_incognito(asked),
                    title=first_title(_question(asked) or "", self.keystone.display))
        found = await self.store.open(chat, None)
        if found is None:
            raise _gone()
        return found

    async def ask(self, principal: Principal, thread_id: str, title: str, agent: str, text: str,
                  incognito: bool = False, *, by_agent: bool = True, depth: str | None = None) -> None:
        """Have a question worked on in a new chat of this person; `by_agent`: an agent wrote it. Asking it again does
        nothing."""
        thread = thread_key(principal, thread_id)
        opened = await self.store.open(Chat(thread=thread, owner=principal.hashed_id(), id=thread_id, agent=agent,
                                            title=title, incognito=incognito), None)
        if opened is None or await self.runs.latest(thread) is not None or await self.queues.holds(thread):
            return
        await self.store.change(thread, title=title)
        await self.queues.add(thread, text, agent=agent, thread_id=thread_id, principal=principal, by_agent=by_agent,
                              incognito=incognito, depth=depth, id=uuid.uuid5(uuid.NAMESPACE_OID, thread).hex[:12])

    async def lasting(self, principal: Principal, name: str) -> str:
        """The id of the one chat of that name: a deleted one can't be opened again, so the next has a number."""
        number = 1
        while await self.store.deleted(thread_key(principal, lasting_chat(name, number))):
            number += 1
        return lasting_chat(name, number)

    async def begin(self, principal: Principal, agent: str, title: str) -> bool:
        """Open its lasting chat with an agent before anything is said there; False when it is there already."""
        thread_id = await self.lasting(principal, agent)
        thread = thread_key(principal, thread_id)
        if await self.store.get(thread) is not None:
            return False
        return await self.store.open(Chat(thread=thread, owner=principal.hashed_id(), id=thread_id, agent=agent,
                                          title=title), None) is not None

    async def ask_there(self, principal: Principal, thread_id: str, title: str, agent: str, text: str, *,
                        props: dict[str, Any], id: str) -> None:
        """Ask it for an agent as the next question of a chat, once under this id; the chat is made if it is new. What
        waits for the person there goes first."""
        thread = thread_key(principal, thread_id)
        chat = await self.store.open(Chat(thread=thread, owner=principal.hashed_id(), id=thread_id, agent=agent,
                                          title=title), None)
        if chat is None:
            raise _gone()
        latest = await self.runs.latest(thread)
        if latest is None and title:
            await self.store.change(thread, title=title)
        await self.queues.add(thread, text, agent=agent, thread_id=thread_id, principal=principal, by_agent=True, id=id,
                              incognito=chat.incognito, props=props,
                              release=latest is None or latest.outcome != "waiting")

    async def refuse_deleted(self, principal: Principal, thread_id: str) -> None:
        if await self.store.deleted(thread_key(principal, thread_id)):
            raise _gone()

    async def begun(self, chat: Chat, principal: Principal, asked: RunAgentInput, run: Run) -> None:
        """The question is being worked on: it may say what the chat is about."""
        question = _question(asked)
        if question is None or chat.named:
            return
        opened = await self.store.open(chat, question)
        if self.titles is not None and opened is not None and not opened.named:
            self._naming.start(self._name(self.titles, opened, principal, run))

    async def _name(self, titles: Titles, chat: Chat, principal: Principal, run: Run) -> None:
        title = await titles.name(chat.opening, principal)
        if title is not None and await self.store.name(chat.thread, title):
            await self.runs.say(run, as_custom(Event(type="chat.titled", agent=run.agent or None,
                                                     data={"thread_id": chat.id, "title": title})))

    async def stop(self) -> None:
        await self._naming.cancel()

    async def recent(self, principal: Principal) -> list[tuple[Chat, ChatSummary]]:
        """The person's `RECENT` chats last used, archived ones aside, with how each stands."""
        found = await self.store.page(principal.hashed_id(), archived=False, limit=RECENT)
        return list(zip(found, await self.summaries(found), strict=True))

    async def summaries(self, chats: list[Chat]) -> list[ChatSummary]:
        threads = [chat.thread for chat in chats]
        latest = await self.runs.latest_of(threads)
        whose = await self.whose(threads) if self.whose is not None and threads else {}
        out = []
        for chat in chats:
            run = latest.get(chat.thread)
            out.append(ChatSummary(**{name: getattr(chat, name) for name in (
                "id", "title", "agent", "pinned", "archived", "created_at", "updated_at")},
                status=None if run is None else run.outcome or "working", run_id=run.key[1] if run else None,
                by=run.agent if run else None, own_agent=whose.get(chat.thread)))
        return out

    async def one(self, principal: Principal, thread_id: str) -> Chat:
        chat = await self.store.get(thread_key(principal, thread_id))
        if chat is None:
            raise NotFoundError(f"no chat '{thread_id}'")
        return chat

    async def incognito(self, principal: Principal, chat: Chat) -> bool:
        """Whether it was asked in as incognito once, here or outside the server."""
        return chat.incognito or await self.keystone.memory.incognito(principal, chat.thread)

    async def delete(self, principal: Principal, thread_id: str) -> None:
        """Nothing of the chat is left but that it was deleted. Its run is stopped first."""
        chat = await self.one(principal, thread_id)
        if (running := await self.runs.running(chat.thread)) is not None:
            await self.reach.cancel(running.key)
        if (running := await self.runs.running(chat.thread)) is not None:
            raise Refused(409, "run.busy", "the chat's run could not be stopped; try again shortly",
                          run_id=running.key[1])
        await self.store.delete(chat.thread)
        await self.queues.forget(chat.thread)
        await self.runs.forget(chat.thread)
        await self.keystone.forget(chat.thread)
        for forget in self.on_delete:
            await forget(chat.thread)


def _gone() -> Refused:
    return Refused(410, "chat.deleted", "this chat was deleted: start a new one")


def _question(asked: RunAgentInput) -> str | None:
    if resume_answers(asked):
        return None
    newest = newest_question(asked)
    return str(newest.content) if newest is not None else None


Find = Callable[[Principal, str, int], Awaitable[list[dict[str, Any]]]]


def chat_routes(app: FastAPI, chats: Chats, find: Find) -> None:
    """`find` looks for words in a person's chats (`keystone.server.searching`)."""
    keystone = chats.keystone

    @app.get("/threads")
    async def listed(principal: Caller, page: Paged, archived: bool = False, search: str | None = None,
                     all: bool = False) -> dict[str, Any]:
        """The last used first, in pages; with `?search=` those with these words, archived or not, all at once. What
        a standing agent did in a chat of its own is left out without `?all=true`: it is told as news."""
        if search is not None:
            require(app, CHAT_SEARCH, principal)
            return {"chats": await find(principal, search, page.size), "next": None}

        async def read(*, limit: int, after: Place | None) -> list[Chat]:
            last = (after[0], thread_key(principal, after[1])) if after else None
            return await chats.store.page(principal.hashed_id(), archived=archived, limit=limit, after=last,
                                          without=None if all else CHAT_OF)

        found, more = await page.of(read, lambda c: (c.updated_at, c.id))
        return {"chats": await chats.summaries(found), "next": more}

    @app.get("/threads/{thread_id}")
    async def shown(thread_id: str, principal: Caller) -> ChatSummary:
        return (await chats.summaries([await chats.one(principal, thread_id)]))[0]

    @app.get("/threads/{thread_id}/messages")
    async def messages(thread_id: str, principal: Caller) -> dict[str, Any]:
        chat = await chats.one(principal, thread_id)
        running = await chats.runs.running(chat.thread)
        agent = chat.agent if chat.agent in keystone.agents else None
        last = (await chats.runs.latest_of([chat.thread])).get(chat.thread)
        return await public_chat(keystone, agent, chat.thread) | {
            "agent": last.agent if last is not None and not was_handed_on(last.request) else chat.agent,
            "running": running.key[1] if running else None,
            "incognito": await chats.incognito(principal, chat)}

    @app.get("/threads/{thread_id}/workflows")
    async def workflows(thread_id: str, principal: Caller) -> dict[str, Any]:
        """The work its agents did piece by piece. What is at work now comes as `workflow.*` events of the run."""
        chat = await chats.one(principal, thread_id)
        agent = chat.agent if chat.agent in keystone.agents else None
        return {"workflows": await workflows_of(keystone, agent, chat.thread)}

    @app.patch("/threads/{thread_id}")
    async def change(thread_id: str, body: ChatChange, principal: Caller) -> ChatSummary:
        chat = await chats.one(principal, thread_id)
        changes = body.model_dump(exclude_none=True)
        if "title" in changes:
            changes["title"] = " ".join(checked_text(changes["title"], LONGEST_TITLE).split())
        changed = await chats.store.change(chat.thread, **changes)
        if changed is None:
            raise NotFoundError(f"no chat '{thread_id}'")
        return (await chats.summaries([changed]))[0]

    @app.delete("/threads/{thread_id}")
    async def delete(thread_id: str, principal: Caller) -> dict[str, bool]:
        await chats.delete(principal, thread_id)
        return {"deleted": True}
