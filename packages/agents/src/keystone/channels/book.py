"""A person's channels, and the chats an agent opens for them. A channel is a topic; a chat stands in one or in none.
Whoever may start a question in a chat (the server) says so with `start`."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

from keystone.channels.config import ChannelsConfig
from keystone.channels.rules import OPENED, ChannelError
from keystone.channels.tools import open_channel_tool, open_thread_tool
from keystone.core.check import named_by
from keystone.core.errors import existing
from keystone.core.hashing import new_id
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.run import RunContext
from keystone.core.state import add_own_words
from keystone.storage import Channel, ChannelsHere, ChannelStore, LastingChannels
from keystone.storage.shared import StoreInUse
from keystone.tools import CHANNEL_TOOLS, OPEN_CHANNEL, OPEN_THREAD

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST_NAME = 80
LONGEST_ABOUT = 500

Start = Callable[[Principal, str, str, str, str, bool], Awaitable[None]]
"""Ask a question in a new chat, once: the person, the chat's id, its title, the agent, the question, incognito."""


class Channels:
    def __init__(self, keystone: Keystone, config: ChannelsConfig | Mapping[str, Any] | None = None, *,
                 store: ChannelStore | None = None) -> None:
        """`config`: the project's `channels:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(ChannelsConfig, "channels", keystone.project, config)
        self.start: Start | None = None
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
            tools.setdefault(OPEN_THREAD, open_thread_tool(self))
        if self.config.open_channels != "never":
            tools.setdefault(OPEN_CHANNEL, open_channel_tool(self))
        keystone.builder.forget()

    def __bool__(self) -> bool:
        """Whether the project uses channels: it has the section, or an agent has one of the tools."""
        return self.keystone.features.channels and (
            self.given or named_by(CHANNEL_TOOLS, self.keystone.agents))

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
        """A run in a chat an agent opened may use what the person had said where it was opened."""
        if not self or ctx.thread_id is None:
            return
        placed = await (await self.store()).placed(ctx.thread_id)
        if placed is not None and placed.by_agent:
            add_own_words(ctx, *placed.said)
            ctx.services[OPENED] = placed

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
