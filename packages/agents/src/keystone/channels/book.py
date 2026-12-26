"""A person's channels, and the chats an agent opens for them. A channel is a topic; a chat stands in one or in none.
Whoever may start a question in a chat (the server) says so with `start`."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from keystone.channels.chats import chat_tools
from keystone.channels.config import ChannelsConfig
from keystone.channels.following import BEFORE, THERE, following_tools, handed_in, work_there
from keystone.channels.handing import HandsOn
from keystone.channels.rules import OPENED, ChannelError, Worker
from keystone.channels.sending import SendsOn
from keystone.channels.tools import chat_along, open_channel_tool, open_thread_tool
from keystone.channels.work import Threads, Work
from keystone.core.check import OWN, named_by
from keystone.core.errors import existing
from keystone.core.hashing import new_id
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec
from keystone.core.state import ENTRY, WITHHELD, add_own_words
from keystone.storage import Channel, ChannelsHere, ChannelStore, LastingChannels
from keystone.storage.shared import StoreInUse
from keystone.tools import CHANGE_CHATS, CHANGE_WORK, CHANNEL_TOOLS, FOLLOW_UP, OPEN_CHANNEL, OPEN_THREAD

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.agents.build import Builder

LONGEST_NAME = 80
LONGEST_ABOUT = 500
LOOKED_THROUGH = 100
"""Chats that agents opened for a person which are looked through, the newest first."""


class Channels:
    def __init__(self, keystone: Keystone, config: ChannelsConfig | Mapping[str, Any] | None = None, *,
                 store: ChannelStore | None = None) -> None:
        """`config`: the project's `channels:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(ChannelsConfig, "channels", keystone.project, config)
        self.threads: Threads | None = None
        """Who works on the chats that agents open: the server."""
        self.own: Callable[[Principal], Awaitable[Sequence[Worker]]] | None = None
        """The agents that a person made, for agents that direct their `own`."""
        self.removed: Callable[[Principal], Awaitable[Collection[str]]] | None = None
        """The project's agents that a person does without."""
        self.on_open: list[Callable[[str, str], Awaitable[None]]] = []
        """Each called with a chat an agent opens and the one it is opened from (their stored threads)."""
        self.opening = asyncio.Lock()
        """One chat is opened after the other, so that a question opens no more than it may."""
        self.store: StoreInUse[ChannelStore] = StoreInUse(keystone, store, ChannelsHere, LastingChannels)
        keystone.services["channels"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.on_run.append(self._note)
        tools = keystone.builder.defined_tools
        if self.config.open_threads != "never":
            keystone.builder.extra_tools.append(self._opens)
            if self.config.long_work == "send_on":
                keystone.builder.extra_middleware.append(self._sends_on)
        for tool in (*following_tools(self), *chat_tools(self)):
            tools.setdefault(tool.name, tool)
        keystone.builder.extra_middleware.append(self._hands_on)
        keystone.builder.notes += [chat_along, handed_in, work_there]
        if self.config.open_channels != "never":
            tools.setdefault(OPEN_CHANNEL, open_channel_tool(self))
        keystone.builder.forget()

    def __bool__(self) -> bool:
        """Whether the project uses channels: it has the section, or an agent has one of the tools."""
        return self.keystone.features.channels and (
            self.given or named_by(CHANNEL_TOOLS, self.keystone.agents))

    def _opens(self, spec: AgentSpec, builder: Builder) -> list[Any]:
        """The tool of an agent that names it: it lists who that agent directs."""
        there = OPEN_THREAD in spec.tool_names() and OPEN_THREAD not in builder.defined_tools
        return [open_thread_tool(self, spec, builder.agents)] if there else []

    @staticmethod
    def _sends_on(spec: AgentSpec, _: Builder) -> list[Any]:
        return [SendsOn()] if spec.role == "assistant" and OPEN_THREAD in spec.tool_names() else []

    def _hands_on(self, spec: AgentSpec, builder: Builder) -> list[Any]:
        return [HandsOn(self, spec, builder.agents)] if spec.hands_on_to else []

    async def worker(self, person: Principal, directs: Sequence[str], name: str | None, itself: str) -> Worker:
        """Who does a piece of work: one of those an agent directs, or where it directs nobody, the agent `itself`.
        The person must be allowed to talk to them, and one they made is found by its name."""
        if not directs:
            return Worker(itself, itself)
        may = self.at_work().may
        gone = await self.removed(person) if self.removed is not None else ()
        there = [Worker(n, n) for n in directs if n in self.keystone.agents and n not in gone and may(person, n)]
        if OWN in directs and self.own is not None:
            there += [w for w in await self.own(person) if may(person, w.agent)]
        wanted = (name or "").strip().casefold()
        found = next((w for w in there if w.name.casefold() == wanted), there[0] if not wanted and len(there) == 1
                     else None)
        if found is None:
            raise ChannelError(f"there is no agent '{name or ''}' for this",
                               fix=f"use one of: {', '.join(w.name for w in there)}" if there else "do the work here")
        return found

    def at_work(self) -> Threads:
        if self.threads is None:
            raise ChannelError("chats of their own are worked on by a server only", fix="do the work here")
        return self.threads

    async def work(self, person: Principal) -> list[Work]:
        """What agents opened for the person lately, the newest first, each with how it stands."""
        if self.threads is None:
            return []
        return await self.threads.stands(await (await self.store()).chats(
            person.hashed_id(), by_agent=True, limit=LOOKED_THROUGH))

    async def tells(self, ctx: RunContext) -> bool:
        """Whether the person will be told when the work that this run gave away has ended."""
        standing = self.keystone.services.get("standing")
        if not self.config.tell_when_done or standing is None or ctx.incognito:
            return False
        told: bool = await standing.tells_of_work(ctx.principal, str(ctx.service(ENTRY)))
        return told

    # what people do

    async def all(self, person: Principal) -> list[Channel]:
        return await (await self.store()).all(person.hashed_id())

    async def add(self, person: Principal, name: str, about: str = "", *, by_agent: bool = False) -> Channel:
        """A new channel, or the open one of that name."""
        made = Channel(id=new_id(), owner=person.hashed_id(), name=_name(name), about=_about(about),
                       by_agent=by_agent)
        added = await (await self.store()).add(made, most=self.config.most)
        if added is None:
            raise ChannelError(f"there are {self.config.most} channels already", fix="archive one first")
        return added

    async def get(self, person: Principal, id: str) -> Channel:
        return existing(await (await self.store()).get(person.hashed_id(), id), f"channel '{id}'")

    async def change(self, person: Principal, id: str, *, name: str | None = None, about: str | None = None,
                     archived: bool | None = None) -> Channel:
        await self.get(person, id)
        given = {"name": None if name is None else _name(name), "about": None if about is None else _about(about),
                 "archived": archived}
        changed = await (await self.store()).change(person.hashed_id(), id,
                                                    **{k: v for k, v in given.items() if v is not None})
        if changed is None:
            raise ChannelError("another open channel has that name", fix="choose another")
        return changed

    async def delete(self, person: Principal, id: str) -> None:
        """Its chats stay, in no channel."""
        await self.get(person, id)
        await (await self.store()).delete(person.hashed_id(), id)

    async def put(self, person: Principal, thread: str, channel: str | None) -> None:
        """Place a chat (its stored thread) in a channel, or in none."""
        if channel is not None:
            await self.get(person, channel)
        await (await self.store()).put(thread, person.hashed_id(), channel)

    # what runs find

    async def named(self, person: Principal, name: str) -> Channel | None:
        """The person's open channel of that name."""
        wanted = _name(name).casefold()
        return next((c for c in await self.all(person) if not c.archived and c.name.casefold() == wanted), None)

    async def _note(self, ctx: RunContext) -> None:
        """A run in a chat an agent opened may use what the person had said where it was opened. One that can follow
        work finds in its context what there is."""
        if not self or ctx.thread_id is None:
            return
        placed = await (await self.store()).placed(ctx.thread_id)
        if placed is not None and placed.by_agent:
            add_own_words(ctx, *placed.said)
            ctx.services[OPENED] = placed
            if placed.after and self.threads is not None:
                ctx.services[BEFORE] = [
                    (work, await self.threads.answer(ctx.principal, work) if work.state == "finished" else None)
                    for work in await self.threads.before(placed)]
            ctx.services[WITHHELD] = {*(ctx.service(WITHHELD) or ()), OPEN_THREAD, FOLLOW_UP, CHANGE_WORK,
                                      CHANGE_CHATS}
        elif FOLLOW_UP in self.keystone.agents[str(ctx.service(ENTRY))].tool_names():
            ctx.services[THERE] = await self.work(ctx.principal)

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).forget(thread)


def _name(name: str) -> str:
    said = " ".join(name.split()).lstrip("#").strip()
    if not said or len(said) > LONGEST_NAME:
        raise ChannelError(f"a channel's name has 1 to {LONGEST_NAME} characters")
    return said


def _about(about: str) -> str:
    said = about.strip()
    if len(said) > LONGEST_ABOUT:
        raise ChannelError(f"what a channel is about fits in {LONGEST_ABOUT} characters")
    return said
