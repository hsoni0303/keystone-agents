"""`make_agent` and `change_agent`: a person has an agent of their own made by saying so in a chat. All that can fail is
looked at before they are asked, and they are asked once, with everything in front of them."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, create_model

from keystone.core.errors import KeystoneError
from keystone.core.holding import Shown, hold, refused, view_of
from keystone.core.question import NO_SAID, YES_SAID, agreed, without_yes
from keystone.core.run import RunContext, current
from keystone.core.standing import Schedule, StandingAgent, StandingError, Weekday
from keystone.core.state import add_own_words
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.words import phrase
from keystone.standing.propose import Following, Proposal, Proposing, told_when
from keystone.standing.triggers import kept_trigger
from keystone.tools import CHANGE_AGENT, MAKE_AGENT
from keystone.verify.numbers import written_numbers
from keystone.verify.typed import allowed_numbers

if TYPE_CHECKING:
    from keystone.own_agents.book import OwnAgents

MAKE = phrase("Shall I make the agent “{name}”? {does}")
CHANGE = phrase("Shall I change the agent “{name}”?")
DELETE = phrase("Shall I delete the agent “{name}”, with what it does by itself, its files and what it remembered? "
                "Its chats stay.")
A_FEW = 3
"""Counts up to this are a way of speaking: "in a sentence or two"."""
SHOWN = {"name", "does", "instructions", "tools", "depth"}
NEWS_OF = phrase("What is new about {names}?")


class Said(BaseModel):
    """What it does by itself, if anything: most only work when somebody asks them."""

    task: str | None = Field(default=None, description=(
        "what it does by itself each time, as a question whole in itself, in the person's words; leave it out when it "
        "only answers, or only tells of news"))
    every: Literal["day", "workday", "week", "month", "minutes"] | None = Field(default=None, description=(
        "how often it does so, when they named set times; with `watch`, how often to look, only when they said so"))
    on: list[Weekday] = Field(default_factory=list, description="the days, for every week")
    day_of_month: int | Literal["last"] | None = Field(default=None, description="for every month")
    minutes: int | None = Field(default=None, description="for every so many minutes")
    at: list[str] = Field(default_factory=list, description="the times of day, as 08:00; leave out when not said")
    watch: str | None = Field(default=None, description=(
        "to tell them when a figure goes above or below a line: the held figure, {p1.price}, which code then reads "
        "again and again. Read it first, with a tool that can be called again; for one on a web page, page_figure"))
    above: float | None = Field(default=None, description="with `watch`: the person's own number")
    below: float | None = Field(default=None, description="with `watch`: the person's own number")
    tell: Literal["always", "changes"] = Field(default="always", description=(
        "with `every`: always, they hear each time, as for a list each Monday; changes: only when something moved, as "
        "for a check they want to hear of when it matters"))


class Made(Said):
    name: str = Field(description="a short name, as the person would call it")
    does: str = Field(description="in one sentence, its job: anything your tools can do")
    label: str = Field(default="", description="its trade in one or two words, as: Research, Letters")
    instructions: str = Field(default="", description=(
        "how it works and what it looks at, as the person would tell it. Fill in what they left open, sensibly and "
        "briefly; they see it before it is made. No figures but theirs"))


class Changed(Said):
    name: str = Field(description="the agent, by the name it has now")
    new_name: str | None = None
    does: str | None = None
    instructions: str | None = Field(default=None, description="all of them, as they are to be from now on")
    tools: list[str] | None = Field(default=None, description="all it has from now on")
    on: list[Weekday] = Field(default_factory=list, description=(
        "every week: all its days from now on, those it has already and the new ones, no others"))
    tell: Literal["always", "changes"] | None = Field(default=None, description=(  # type: ignore[assignment]
        "always: they hear each time; changes: only when something moved"))
    delete: bool = Field(default=False, description="true: only when the person wants it gone")


def own_agent_tools(book: OwnAgents) -> list[BaseTool]:
    tools = "\n".join(f"- {name}: {what}" for name, what in book.choices().items())
    made, changed = _form(book, Made), _form(book, Changed)
    made = create_model("Make", __base__=made, tools=(list[str], Field(description=(
        "what its job can need, by the names listed above: rather one more than one too few"))))
    asks = "Don't ask first: this tool shows them everything and asks once."
    if book.config.make == "allow":
        asks = ("It is made at once, without a question. Make one too when you find that a job is better in the hands "
                "of one who stays with it, and tell them whom you made.")
    feeds = f" What can be followed: {', '.join(_feeds(book))}." if _feeds(book) else ""

    async def make_agent(runtime: Runtime, **fields: Any) -> Shown:
        ctx = current(runtime)
        try:
            return await _make(book, ctx, runtime, made.model_validate(_given(fields)))
        except KeystoneError as exc:
            return refused(f"Not made: {exc.advice}")

    async def change_agent(runtime: Runtime, **fields: Any) -> Shown:
        ctx = current(runtime)
        try:
            return await _change(book, ctx, runtime, changed.model_validate(_given(fields)))
        except KeystoneError as exc:
            return refused(f"Not changed: {exc.advice}")

    return [
        own_tool(make_agent, schema=made, holds=True, needs_person=True, does="arranges", description=(
            "Make an agent of the person's own: a lasting teammate with a name, a job, its own chat and memory, whom "
            "they, you and the others can write to at any time. Any job: research, writing, work on websites, looking "
            "after a customer, keeping watch over something. It may work by itself as well, at set times or when a "
            "figure moves, but needn't. Use this, and no other tool, whenever they want somebody for a job, or "
            f"something kept track of, followed or watched. {asks}{feeds}\nTools it may have:\n{tools}")),
        own_tool(change_agent, schema=changed, holds=True, needs_person=True, does="changes", description=(
            "Change or delete an agent that the person made. With its name alone you see how it is now: look before "
            "you add to its days, tools or instructions. Then give only what changes; they are asked once. Tools it "
            f"may have:\n{tools}"))]


def _given(fields: dict[str, Any]) -> dict[str, Any]:
    """What the agent said: a list it left out comes here empty."""
    return {k: v for k, v in fields.items() if v is not None and (v != [] or k == "tools")}


def _feeds(book: OwnAgents) -> list[str]:
    return list(book.standing.feeds) if book.standing is not None else []


def _form(book: OwnAgents, form: type[BaseModel]) -> type[Any]:
    """With what this project has: feeds to follow, and steps of depth."""
    more: dict[str, Any] = {}
    if _feeds(book):
        more["follow"] = (list[str], Field(default_factory=list, description=(
            "the names of what it follows all the time, as the person's data has them: they are told at any news")))
        more["feed"] = (str | None, Field(default=None, description="which feed, only where there are several"))
    if steps := book.keystone.builder.depths:
        more["depth"] = (str | None, Field(default=None, description=(
            f"how deep it works, one of: {', '.join(steps)}. Only when the person asks for more or less")))
    return create_model(form.__name__, __base__=form, **more)


def _own_figures(ctx: RunContext, runtime: Any, *texts: str) -> None:
    """What stands in an agent's words counts as its person's: a figure the model made up must not get in there."""
    allowed = allowed_numbers(ctx, messages_of(runtime), (), None)
    if typed := sorted(n for n in written_numbers("\n".join(texts), ctx.display) - allowed if n > A_FEW):
        raise StandingError(f"{typed[0]:g} is not the person's own number", fix="write it without the figure")


def _job(book: OwnAgents, ctx: RunContext, runtime: Any, asked: Any, name: str, does: str) -> dict[str, Any] | None:
    """What it is to do by itself, if anything."""
    follow = list(getattr(asked, "follow", ()))
    if not follow and asked.every is None and asked.watch is None:
        return None
    if book.standing is None:
        raise StandingError("agents can't work by themselves here", fix="make it without set times")
    goal = asked.task or (ctx.display.say(NEWS_OF, names=", ".join(follow)) if follow else does)
    fields = {"name": name, "goal": goal, "agent": book.entry}
    if follow:
        proposal: Proposal = Following.model_validate(
            fields | {"when": "updates", "follow": follow, "feed": asked.feed})
    elif asked.watch:
        proposal = Proposal.model_validate(fields | {"when": "line"} | asked.model_dump(
            include={"watch", "above", "below", "every", "on", "day_of_month", "minutes", "at"}))
    else:
        proposal = Proposal.model_validate(fields | {"when": "schedule"} | asked.model_dump(
            include={"every", "on", "day_of_month", "minutes", "at"}))
    work = Proposing(book.standing, ctx, runtime, proposal)
    return {"name": name, "goal": work.goal(), "trigger": kept_trigger(work.trigger()),
            "tell": "changes" if follow or asked.watch else asked.tell, "depth": getattr(asked, "depth", None)}


async def _make(book: OwnAgents, ctx: RunContext, runtime: Any, asked: Any) -> Shown:
    from keystone.own_agents.book import OwnDraft

    if book.config.make == "never":
        raise StandingError("agents make no agents here", fix="tell the person that they make them themselves")
    _own_figures(ctx, runtime, asked.name, asked.does, asked.instructions)
    person, draft = ctx.principal, OwnDraft(name=asked.name, does=asked.does, label=asked.label[:40],
                                            instructions=asked.instructions, tools=asked.tools,
                                            depth=getattr(asked, "depth", None))
    made = await book.checked(person, draft)
    job = _job(book, ctx, runtime, asked, made.name, made.does)
    seen = await book.check_job(person, job) if job is not None else None
    shown = made.model_dump(include=SHOWN) | {
        "jobs": [_words(book, seen)] if seen is not None else []}
    if not _at_once(book, by_itself=job is not None):
        yes, answer = agreed(ctx, ctx.display.say(MAKE, name=made.name, does=made.does), YES_SAID, NO_SAID,
                             themselves=True, about={"own_agent": shown})
        if not yes:
            return refused(f"The agent was not made. {without_yes(answer, NO_SAID)}")
    made = await book.make(person, draft, [job] if job is not None else [])
    ctx.emit("agent.made", id=made.id, name=made.name)
    return _held(ctx, MAKE_AGENT, shown, "Made: it stands among their agents, where they can change or delete it, and "
                                         "works from now on. Nothing is left to confirm. Is there work for it already, "
                                         "write it to it with message_agent if you have that. Say in a sentence whom "
                                         "you made and what it does.")


def _at_once(book: OwnAgents, *, by_itself: bool) -> bool:
    """Whether one is made without asking first. What works by itself follows the project's rule for that."""
    return book.config.make == "allow" and (
        not by_itself or (book.standing is not None and book.standing.config.from_chat == "allow"))


async def _change(book: OwnAgents, ctx: RunContext, runtime: Any, asked: Any) -> Shown:
    person, there = ctx.principal, await book.named(ctx.principal, asked.name)
    if asked.delete:
        yes, answer = agreed(ctx, ctx.display.say(DELETE, name=there.name), YES_SAID, NO_SAID, themselves=True)
        if not yes:
            return refused(f"It was not deleted. {without_yes(answer, NO_SAID)}")
        await book.delete(person, there.id)
        ctx.emit("agent.deleted", id=there.id, name=there.name)
        return _held(ctx, CHANGE_AGENT, {"name": there.name}, "Deleted, on the person's yes. Its chats stay.")
    jobs = await book.jobs(person, there.id)
    # they said yes to these words before
    add_own_words(ctx, there.name, there.does, there.instructions, *(j.goal for j in jobs))
    asked = _completed(asked, jobs)
    changes = _given({"name": asked.new_name} | {
        k: getattr(asked, k, None) for k in ("does", "instructions", "tools", "depth")})
    _own_figures(ctx, runtime, *(str(v) for k, v in changes.items() if k != "tools"))
    checked = await book.checked_change(person, there.id, changes)
    job = _job(book, ctx, runtime, asked, checked.get("name", there.name), checked.get("does", there.does))
    seen = await book.check_job(person, job, new=False) if job is not None else None
    if not checked and seen is None:
        now = there.model_dump(include=SHOWN) | {"jobs": [_words(book, j) for j in jobs]}
        return _held(ctx, CHANGE_AGENT, now, "Nothing was changed: this is how it is now.")
    shown = checked | ({"jobs": [_words(book, seen)]} if seen is not None else {})
    yes, answer = agreed(ctx, ctx.display.say(CHANGE, name=there.name), YES_SAID, NO_SAID, themselves=True,
                         about={"own_agent": {"name": there.name, "changes": shown}})
    if not yes:
        return refused(f"It was not changed. {without_yes(answer, NO_SAID)}")
    if checked:
        await book.change(person, there.id, checked)
    if job is not None:
        await book.set_job(person, there.id, job)
    ctx.emit("agent.changed", id=there.id, name=checked.get("name", there.name))
    return _held(ctx, CHANGE_AGENT, {"name": there.name, "changes": shown}, "Changed, on the person's yes.")


def _completed(asked: Any, jobs: Sequence[StandingAgent]) -> Any:
    """Who adds a day to its set times leaves the rest as it is."""
    times = {"task", "every", "on", "day_of_month", "minutes", "at", "tell"}
    before = next((j for j in jobs if j.kind == "schedule"), None)
    if before is None or not times & asked.model_fields_set:
        return asked
    schedule = Schedule.model_validate(before.trigger["schedule"])
    now = {"task": before.goal, "tell": before.tell, "every": schedule.every, "on": list(schedule.on),
           "day_of_month": schedule.day, "minutes": schedule.minutes, "at": [f"{t:%H:%M}" for t in schedule.at]}
    if asked.every not in (None, schedule.every):  # other days altogether
        now = {k: now[k] for k in ("task", "tell", "at")}
    return asked.model_copy(update={k: v for k, v in now.items() if k not in asked.model_fields_set})


def _words(book: OwnAgents, job: StandingAgent) -> dict[str, str]:
    assert book.standing is not None
    return {"does": job.goal, "runs": book.standing.words(job), "told": told_when(job.tell)}


def _held(ctx: RunContext, tool: str, what: dict[str, Any], note: str) -> Shown:
    return view_of(ctx, hold(ctx, what, source=tool, args={"run": ctx.run_id}), note=note)
