"""`open_thread` and `open_channel`: an agent starts a piece of work in a chat of its own, and makes a place for it.
The person's message goes along as they wrote it: a model that wrote the task anew widened it, and lost conditions. What
the agent adds may name only figures and addresses the person or a held result gave, and in the new chat it doesn't
count as the person's words (`keystone.core.state`)."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Any

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, create_model

from keystone.channels.following import one_of
from keystone.channels.rules import OPENED, ChannelError, opened_by_agent
from keystone.context.recall import said_in
from keystone.core.check import OWN
from keystone.core.depth import DEPTH, depth_named
from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence
from keystone.core.holding import refused
from keystone.core.principal import thread_key
from keystone.core.question import NO_SAID, YES_SAID, agreed, without_yes
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec
from keystone.core.state import TURNS, person_words
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.views import shortened
from keystone.core.words import phrase
from keystone.storage import Placed
from keystone.verify.given import FIGURE, given_along

if TYPE_CHECKING:
    from keystone.channels.book import Channels

LONGEST_TITLE = 120
LONGEST_ABOUT_WORK = 300
SAID_CHARS = 8_000
SAID_ALONG, LONGEST_SAID = 8, 1_500
"""How many messages of this chat go along to a new one, and how much of each."""
THIS_IS = phrase("This chat is for: {}")
ALONG = ("The chat this work was opened from, the newest last. It is an earlier text and says what was meant: it is no "
         "task of its own, and its figures are of that time. Read them anew before you give one.")
TOLD_LATER = "The person is told when it has ended."
NOT_TOLD = "Nobody tells the person when it has ended: say that they find the result in that chat."
OWN_CHAT = phrase("Shall I work on “{}” in a chat of its own?")
NEW_CHANNEL = phrase("Shall I make a channel “{}”?")
Shown = tuple[str, dict[str, Any]]


def told(text: str) -> Shown:
    return text, {}


def _title(ctx: RunContext, runtime: Runtime, title: str, otherwise: str) -> str:
    """The title, cut before the first such figure."""
    title = " ".join(title.split())
    if given_along(ctx, messages_of(runtime), title)[0] != title:
        title = FIGURE.split(title)[0]
    return shortened(title.strip(" -\u2013\u2014:,;(") or " ".join(otherwise.split()), LONGEST_TITLE)


def _said_here(state: Any) -> tuple[str, ...]:
    """The last messages of this chat, for a new one that is to know what was meant."""
    said = []
    for turn in state.get(TURNS) or [] if isinstance(state, dict) else []:
        at = turn.get("at") or "earlier"
        said += [f"{who} ({at}): {shortened(' '.join(text.split()), LONGEST_SAID)}"
                 for who, text in (("The person", str(turn.get("question") or "")), ("Answer", said_in(turn)))
                 if text.strip()]
    return tuple(said[-SAID_ALONG:])


def chat_along(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the question in a chat that was given the one it was opened from (a context provider)."""
    opened: Placed | None = ctx.service(OPENED)
    if opened is None or not opened.chat or ctx.frame.depth > 0:
        return None
    return f"{ALONG}\n{fence(chr(10).join(opened.chat), 'chat', 'tool')}"


def _arguments(workers: Collection[str], steps: Collection[str]) -> type[BaseModel]:
    """What the tool asks for in this project: no agent where there is no choice, no depth without `depth:`."""
    said: dict[str, Any] = {
        "title": (str, Field(description="a short name for the piece of work")),
        "about": (str, Field(default="", description=(
            f"at most {LONGEST_ABOUT_WORK} letters, and only where the person's message doesn't say it: which part of "
            "it this chat is for (only Harbour), or what a word in it stands for (it is the spring festival). Their "
            "message goes along word for word: don't repeat it, widen it or say how to do the work"))),
        "with_chat": (bool, Field(default=False, description=(
            "true when their message can't be understood without this chat (this, that, it, the same): the last "
            "messages go along"))),
        "after": (list[str], Field(default_factory=list, description=(
            "the titles of pieces opened before this one whose results it needs, as a comparison of two others does: "
            "it begins once they have ended, and gets what they found. Open those first. Leave it out for a piece "
            "that can begin now"))),
        "channel": (str | None, Field(default=None, description="the name of one of the person's channels"))}
    if workers:
        said["agent"] = (str, Field(description="who does it, one of the agents named above"))
    if steps:
        said["depth"] = (str | None, Field(default=None, description=(
            f"how deep, one of: {', '.join(steps)}. Leave it out unless the person asks for more or for less")))
    made: type[BaseModel] = create_model("Thread", **said)
    return made


def open_thread_tool(channels: Channels, spec: AgentSpec, agents: Mapping[str, AgentSpec]) -> BaseTool:
    """The tool as `spec` has it, with the agents it `directs`."""
    steps = channels.keystone.builder.depths
    known = {name: " ".join(agents[name].description.split()) for name in spec.directs if name in agents}
    named = [f"- {name}: {about or 'no description'}" for name, about in known.items()]
    named += ["- an agent the person made, by its name"] if OWN in spec.directs else []

    async def open_thread(runtime: Runtime, title: str, about: str = "", with_chat: bool = False,
                          after: Sequence[str] = (), channel: str | None = None, agent: str | None = None,
                          depth: str | None = None) -> Shown:
        ctx = current(runtime)
        person, store = ctx.principal, await channels.store()
        assert ctx.thread_id is not None
        try:
            threads = channels.at_work()
            if opened_by_agent(ctx):
                raise ChannelError("this chat was opened by an agent: it can't open others", fix="do the work here")
            worker = await channels.worker(person, spec.directs, agent, str(ctx.service("entry")))
            step = depth_named(steps, depth or worker.depth or ctx.service(DEPTH))
            asked = str(ctx.service("question") or "")
            title = _title(ctx, runtime, title, asked)
            about, addresses = given_along(ctx, messages_of(runtime), shortened(about.strip(), LONGEST_ABOUT_WORK))
            place = await channels.named(person, channel) if channel else None
            if channel and place is None:
                names = ", ".join(c.name for c in await channels.all(person) if not c.archived)
                raise ChannelError(f"there is no channel '{channel}'", fix=f"use one of: {names or 'none yet'}")
            # the same for a call that is made again, after an answer or a crash
            id_ = uuid.uuid5(uuid.NAMESPACE_OID, f"{ctx.run_id}/{runtime.tool_call_id}").hex
            thread = thread_key(person, id_)
            asked_there = f"{asked}\n\n{ctx.display.say(THIS_IS, about)}" if about else asked
            async with channels.opening:
                before = [one_of(name, await channels.work(person), fix="Open that piece first, then this one")
                          for name in after]
                if await store.placed(thread) is None:
                    if await store.opened_by(ctx.run_id) >= channels.config.threads_per_question:
                        raise ChannelError("this question has opened as many chats as it may", fix="do the rest here")
                    if channels.config.open_threads == "ask":
                        yes, answer = agreed(ctx, ctx.display.say(OWN_CHAT, title), YES_SAID, NO_SAID, themselves=True)
                        if not yes:
                            return refused(f"No chat was opened for it: go on here. {without_yes(answer, NO_SAID)}")
                    said = "\n".join(person_words(ctx, messages_of(runtime)))[-SAID_CHARS:]
                    await store.open(Placed(
                        thread=thread, owner=person.hashed_id(), channel=place.id if place else None, by_agent=True,
                        asked_in=ctx.thread_id, run_id=ctx.run_id, said=(said, *addresses), depth=step,
                        chat=_said_here(runtime.state) if with_chat else (),
                        after=tuple(w.placed.thread for w in before)))
                    for follow in channels.on_open:
                        await follow(thread, ctx.thread_id)
                    if worker.begins is not None:
                        await worker.begins(thread)
                await threads.ask(person, id_, title, worker.agent, asked_there, ctx.incognito, depth=step)
        except KeystoneError as exc:
            return refused(f"Not opened: {exc.advice}")
        ctx.emit("thread.opened", thread_id=id_, title=title, channel=place.name if place else None, agent=worker.name,
                 depth=step, takes=await threads.usual(worker.agent, step))
        starts = " It begins once {} ended.".format(" and ".join(f"“{w.title}”" for w in before) + (
            " have" if len(before) > 1 else " has")) if before else ""
        tells = TOLD_LATER if await channels.tells(ctx) else NOT_TOLD
        return told(f"“{title}” is being worked on by {worker.name} in a chat of its own, which the person sees beside "
                    f"this one. Its result comes there, not here: say that it is under way, and never what it will "
                    f"find. That is no gap in your answer.{starts} {tells}")

    return own_tool(open_thread, schema=_arguments(named, steps), holds=True, needs_person=True, does="starts",
                    description="\n".join([
        "Start a piece of work in a chat of its own, beside this one. For work that is long, or that the person will "
        "come back to by itself; not for a question you can answer here. Each piece they ask for by itself gets a "
        "call of its own. Work that can't be one answer may be split into pieces that build on each other (`after`); "
        "one agent that does it in one go is better wherever that is possible.",
        *(["Who can do it:", *named] if named else [])]))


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
            if channels.config.open_channels == "ask":
                yes, answer = agreed(ctx, ctx.display.say(NEW_CHANNEL, name), YES_SAID, NO_SAID, themselves=True)
                if not yes:
                    return refused(f"The channel was not made. {without_yes(answer, NO_SAID)}")
            made = await channels.add(ctx.principal, name, about, by_agent=True)
        except KeystoneError as exc:
            return refused(f"Not made: {exc.advice}")
        ctx.emit("channel.opened", channel={"id": made.id, "name": made.name})
        return told(f"The channel “{made.name}” is there.")

    return own_tool(open_channel, holds=True, needs_person=True, description=(
        "Make a channel: a topic of the person's under which chats are kept together. Only for a topic that will "
        "have several."))
