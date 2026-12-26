"""Channels over HTTP, for their person: `GET/POST /channels`, `GET/PATCH/DELETE /channels/{id}`, the chats in one
(`GET /channels/{id}/threads`), where a chat stands (`PUT /threads/{id}/channel`), and what an agent opened from it
(`GET /threads/{id}/opened`) or from any (`GET /work`), each with how its work stands."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.channels import ChannelError, Channels
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.server.capabilities import CHANNELS, requires
from keystone.server.chats import Chats
from keystone.server.errors import refuse_with
from keystone.server.paging import Paged
from keystone.server.work import ServedThreads
from keystone.storage import Channel, Placed

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(CHANNELS))]


class New(BaseModel):
    name: str
    about: str = ""


class Changed(BaseModel):
    name: str | None = None
    about: str | None = None
    archived: bool | None = None


class Where(BaseModel):
    channel: str | None
    """A channel's id; null takes the chat out of its channel."""


def _shown(channel: Channel) -> dict[str, Any]:
    return {k: getattr(channel, k) for k in ("id", "name", "about", "by_agent", "archived", "created_at")}


def channel_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    """The routes; and this server is now where agents open chats. `Channels` made for the Keystone before are used."""
    channels: Channels = keystone.service("channels", Channels)
    channels.threads = ServedThreads(keystone, chats, app)
    refuse_with(app, 422, ChannelError)

    @app.get("/channels")
    async def listed(person: Person) -> list[dict[str, Any]]:
        return [_shown(c) for c in await channels.all(person)]

    @app.post("/channels")
    async def add(body: New, person: Person) -> dict[str, Any]:
        """A new channel, or the open one of that name."""
        return _shown(await channels.add(person, body.name, body.about))

    @app.get("/channels/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return _shown(await channels.get(person, id))

    @app.patch("/channels/{id}")
    async def change(id: str, body: Changed, person: Person) -> dict[str, Any]:
        return _shown(await channels.change(person, id, name=body.name, about=body.about, archived=body.archived))

    @app.delete("/channels/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        """Its chats stay, in no channel."""
        await channels.delete(person, id)
        return {"deleted": True}

    @app.get("/channels/{id}/threads")
    async def in_it(id: str, person: Person, page: Paged) -> dict[str, Any]:
        await channels.get(person, id)
        store = await channels.store()
        found, more = await page.of(partial(store.chats, person.hashed_id(), channel=id),
                                    lambda p: (p.created_at, p.thread))
        return {"threads": await _chats(chats, found), "next": more}

    @app.put("/threads/{thread_id}/channel")
    async def put(thread_id: str, body: Where, person: Person) -> dict[str, Any]:
        chat = await chats.one(person, thread_id)
        await channels.put(person, chat.thread, body.channel)
        return {"thread_id": thread_id, "channel": body.channel}

    @app.get("/work")
    async def work(person: Person, page: Paged) -> dict[str, Any]:
        """All that agents opened for the person, whichever chat it was asked in, the newest first."""
        found, more = await page.of(partial((await channels.store()).chats, person.hashed_id(), by_agent=True),
                                    lambda p: (p.created_at, p.thread))
        return {"work": await _chats(chats, found), "next": more}

    @app.get("/threads/{thread_id}/opened")
    async def opened(thread_id: str, person: Person) -> list[dict[str, Any]]:
        """What agents opened from this chat, the newest first."""
        return await _chats(chats, await (await channels.store()).chats(
            person.hashed_id(), asked_in=thread_key(person, thread_id)))


async def _chats(chats: Chats, found: Sequence[Placed]) -> list[dict[str, Any]]:
    """The chats as `GET /threads` lists them, with where they stand and come from."""
    ids = {p.asked_in for p in found if p.asked_in}
    threads = [*(p.thread for p in found), *ids]
    there = {c.thread: c for c in await asyncio.gather(*(chats.store.get(t) for t in threads)) if c is not None}
    placed = [p for p in found if p.thread in there]
    summaries = await chats.summaries([there[p.thread] for p in placed])
    return [summary.model_dump(mode="json") | {
        "channel": p.channel, "by_agent": p.by_agent, "depth": p.depth,
        "after": [public_thread(t) for t in p.after],
        "asked_in": there[p.asked_in].id if p.asked_in in there else None}
        for p, summary in zip(placed, summaries, strict=True)]
