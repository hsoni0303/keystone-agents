"""`open_thread` and `open_channel`: an agent starts a piece of work in a chat of its own, and makes a place for it.
The task is the agent's text. It may name only figures and addresses the person or a held result gave, and in the new
chat it doesn't count as the person's words (`keystone.core.state`)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Annotated, Any

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.channels.rules import ChannelError, opened_by_agent
from keystone.core.errors import KeystoneError
from keystone.core.holding import refused
from keystone.core.principal import thread_key
from keystone.core.question import NO_SAID, YES_SAID, agreed
from keystone.core.references import BRACED
from keystone.core.run import RunContext, current
from keystone.core.state import person_words
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.words import phrase
from keystone.storage import Placed
from keystone.verify.given import stated

if TYPE_CHECKING:
    from keystone.channels.book import Channels

LONGEST_TITLE = 120
LONGEST_TASK = 4_000
SAID_CHARS = 8_000
OWN_CHAT = phrase("Shall I work on “{}” in a chat of its own?")
NEW_CHANNEL = phrase("Shall I make a channel “{}”?")
Shown = tuple[str, dict[str, Any]]


def told(text: str) -> Shown:
    return text, {}


def _task(ctx: RunContext, runtime: Runtime, title: str, task: str) -> tuple[str, str, list[str]]:
    """The title and the task as they may be given, and the addresses they name."""
    title, task = " ".join(title.split())[:LONGEST_TITLE], task.strip()
    if not title or not task or len(task) > LONGEST_TASK:
        raise ChannelError(f"it needs a title, and a task of at most {LONGEST_TASK} characters")
    both = f"{title}\n{task}"
    if BRACED.search(both):
        raise ChannelError("the new chat doesn't hold what this one does, so its task can't refer to it",
                           fix="say what to find out, and it is read there anew")
    return title, task, stated(ctx, messages_of(runtime), both)


def open_thread_tool(channels: Channels) -> BaseTool:
    async def open_thread(
            title: Annotated[str, Field(description="a short name for the piece of work")],
            task: Annotated[str, Field(description=(
                "what the person asked for, in their own words where you can, and no more than that: add only what the "
                "new chat can't know from it, since it doesn't see this one. Don't widen it, and don't list what the "
                "answer should hold unless they did. No figures or addresses but those the person gave"))],
            runtime: Runtime,
            channel: Annotated[str | None, Field(description="the name of one of the person's channels")] = None,
    ) -> Shown:
        ctx = current(runtime)
        person, store = ctx.principal, await channels.store()
        try:
            if channels.start is None or ctx.thread_id is None:
                raise ChannelError("chats of their own are worked on by a server only", fix="do the work here")
            if opened_by_agent(ctx):
                raise ChannelError("this chat was opened by an agent: it can't open others", fix="do the work here")
            title, task, addresses = _task(ctx, runtime, title, task)
            place = await channels.named(person, channel) if channel else None
            if channel and place is None:
                names = ", ".join(c.name for c in await channels.all(person) if not c.archived)
                raise ChannelError(f"there is no channel '{channel}'", fix=f"use one of: {names or 'none yet'}")
            # the same for a call that is made again, after an answer or a crash
            id_ = uuid.uuid5(uuid.NAMESPACE_OID, f"{ctx.run_id}/{runtime.tool_call_id}").hex
            thread = thread_key(person, id_)
            async with channels.opening:
                if await store.placed(thread) is None:
                    if await store.opened_by(ctx.run_id) >= channels.config.threads_per_question:
                        raise ChannelError("this question has opened as many chats as it may", fix="do the rest here")
                    if channels.config.open_threads == "ask" and not agreed(
                            ctx, ctx.display.say(OWN_CHAT, title), YES_SAID, NO_SAID, themselves=True)[0]:
                        return refused("The person doesn't want a chat for it. Go on here.")
                    said = "\n".join(person_words(ctx, messages_of(runtime)))[-SAID_CHARS:]
                    await store.open(Placed(
                        thread=thread, owner=person.hashed_id(), channel=place.id if place else None, by_agent=True,
                        asked_in=ctx.thread_id, run_id=ctx.run_id, said=(said, *addresses)))
                    for follow in channels.on_open:
                        await follow(thread, ctx.thread_id)
            await channels.start(person, id_, title, str(ctx.service("entry")), task, ctx.incognito)
        except KeystoneError as exc:
            return refused(f"Not opened: {exc.advice}")
        ctx.emit("thread.opened", thread_id=id_, title=title, channel=place.name if place else None)
        return told(f"“{title}” is being worked on in a chat of its own, which the person sees beside this one. Its "
                    "result comes there, not here: say that it is under way, and never what it will find.")

    return own_tool(open_thread, holds=True, needs_person=True, description=(
        "Start a piece of work in a chat of its own, beside this one. For work that is long, or that the person will "
        "come back to by itself; not for a question you can answer here."))


def open_channel_tool(channels: Channels) -> BaseTool:
    async def open_channel(
            name: Annotated[str, Field(description="a short name for the topic, such as Spring programme")],
            runtime: Runtime,
            about: Annotated[str, Field(description="in one sentence, what belongs in it")] = "",
    ) -> Shown:
        ctx = current(runtime)
        try:
            if await channels.named(ctx.principal, name) is not None:
                return told(f"There is a channel “{name}” already: use it.")
            if channels.config.open_channels == "ask" and not agreed(
                    ctx, ctx.display.say(NEW_CHANNEL, name), YES_SAID, NO_SAID, themselves=True)[0]:
                return refused("The person doesn't want that channel.")
            made = await channels.add(ctx.principal, name, about, by_agent=True)
        except KeystoneError as exc:
            return refused(f"Not made: {exc.advice}")
        ctx.emit("channel.opened", channel={"id": made.id, "name": made.name})
        return told(f"The channel “{made.name}” is there.")

    return own_tool(open_channel, holds=True, needs_person=True, description=(
        "Make a channel: a topic of the person's under which chats are kept together. Only for a topic that will "
        "have several."))
