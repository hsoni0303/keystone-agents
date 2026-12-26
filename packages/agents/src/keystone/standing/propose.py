"""`propose_standing_agent`: an agent in a chat drafts a standing agent ("check this every Monday"). It is a proposal:
what it watches is named by reference to what is held, code works out the times and reads it once, and nothing runs
until the person confirms it (G10)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field, ValidationError, create_model
from pydantic.json_schema import SkipJsonSchema
from text_to_num import alpha2digit

from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.pack import Calendar, calendar_of
from keystone.core.principal import Principal, thread_key
from keystone.core.references import BRACED, resolve, unresolved_reason
from keystone.core.run import RunContext, current
from keystone.core.standing import Schedule, StandingAgent, StandingError, Weekday, zone
from keystone.core.state import WITHHELD
from keystone.core.tooling import Runtime, messages_of, problems_said, with_meta, with_runtime
from keystone.core.units import is_number
from keystone.standing.recipes import recipe_of, team_tools
from keystone.standing.triggers import (
    BandTrigger,
    ListTrigger,
    OnceTrigger,
    ScheduleTrigger,
    Trigger,
    kept_trigger,
    trigger_of,
)
from keystone.tools import MAKE_AGENT, PROPOSE_STANDING
from keystone.tools.period import day_of
from keystone.verify.numbers import written_numbers
from keystone.verify.typed import allowed_numbers

if TYPE_CHECKING:
    from keystone.standing.book import Standing

HOUR = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")


class Proposal(BaseModel):
    name: str = Field(description="a short name, such as Overdue loans")
    goal: str = Field(description=(
        "the question it answers each time, whole in itself, in the person's words: it is asked without this chat. "
        "Not what changed: code compares each answer with the one before. No figures from your answer"))
    when: Literal["schedule", "once", "line", "new_rows"] = Field(description=(
        "schedule: at set times; once: one time, a reminder; line: when a held figure goes above or below a line; "
        "new_rows: when a held list has new entries"))
    every: Literal["day", "workday", "week", "month", "minutes"] | None = Field(default=None, description=(
        "schedule: how often. line and new_rows: how often to look, only when the person says so"))
    on: list[Weekday] = Field(default_factory=list, description="the days, for every week")
    day_of_month: int | Literal["last"] | None = Field(default=None, description="for every month")
    minutes: int | None = Field(default=None, description="for every so many minutes")
    at: list[str] = Field(default_factory=list, description="the times of day, as 08:00; leave out when not said")
    date: str | None = Field(default=None, description=(
        "once: the day as the person said it: friday, tomorrow, in 3 days, in 2 hours, 2026-03-01"))
    watch: str | None = Field(default=None, description=(
        "line: the held figure, {p1.count}; new_rows: the held list, {p1.rows}"))
    above: float | str | None = Field(default=None, description=(
        "line: the person's own number, or a held one, {p1.goal}"))
    below: float | str | None = None
    tell: Literal["changes", "always"] = Field(default="changes", description=(
        "always: only when the person wants to hear each time, even when nothing moved"))
    asks: bool = Field(default=False, description=(
        "true: only when the person says that it may ask them, or wait for their approval, while it works"))
    agent: str | None = Field(default=None, description=(
        "who does it, by name, where you were told that you can't work by yourself; else leave it out"))
    channel: str | None = Field(default=None, description=(
        "the name of the person's channel it reports into, only when they named one"))
    depth: SkipJsonSchema[str | None] = None


class Following(Proposal):
    """With a feed, something can be followed all the time."""

    when: Literal["schedule", "once", "line", "new_rows", "updates"] = Field(description=(  # type: ignore[assignment]
        "schedule: at set times; once: one time, a reminder; line: when a held figure goes above or below a line; "
        "new_rows: when a held list has new entries; updates: at any news of something, when they want to be kept "
        "up to date on it and name no time and no figure"))
    follow: list[str] = Field(default_factory=list, description=(
        "updates: the names of what is followed, one or several, as the person's data has them"))
    feed: str | None = Field(default=None, description="updates: which feed, only where you were told of several")


def _times(given: list[str]) -> list[str]:
    wrong = [t for t in given if not HOUR.fullmatch(t.strip())]
    if wrong:
        raise StandingError(f"'{wrong[0]}' is no time of day", fix="write it as 08:00")
    return [t.strip().zfill(5) for t in given] or ["08:00"]


def _schedule(asked: Proposal, timezone: str, otherwise: Schedule | None = None) -> Schedule:
    if asked.every is None:
        if otherwise is None:
            raise StandingError("say in `every` how often")
        return otherwise
    fields: dict[str, Any] = {"every": asked.every, "at": _times(asked.at), "timezone": timezone}
    fields |= {"on": asked.on} if asked.every == "week" else {}
    fields |= {"day": asked.day_of_month} if asked.every == "month" else {}
    fields |= {"minutes": asked.minutes} if asked.every == "minutes" else {}
    try:
        return Schedule.model_validate(fields)
    except ValidationError as exc:
        raise StandingError(problems_said(exc, "when")) from exc


def moment_of(words: str, times: list[str], now: datetime, calendar: Calendar) -> datetime:
    """The moment that words name, counted from `now` in its own zone. A weekday is the next one to come."""
    if m := re.fullmatch(r"in (?:an?|(\d+)) (minute|hour)s?", alpha2digit(" ".join(words.lower().split()), "en")):
        later = now.astimezone(UTC) + timedelta(**{f"{m.group(2)}s": int(m.group(1) or 1)})  # clocks may change by then
        return later.astimezone(now.tzinfo)
    day = day_of(words, now.date(), calendar)
    hour, minute = map(int, _times(times)[0].split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)


class Proposing:
    """One call of the tool, being read."""

    def __init__(self, standing: Standing, ctx: RunContext, runtime: Any, asked: Proposal) -> None:
        self.standing, self.ctx, self.asked = standing, ctx, asked
        self.calendar = calendar_of(ctx.pack)
        self.timezone = ctx.principal.timezone or self.calendar.timezone
        self.own = allowed_numbers(ctx, messages_of(runtime), (), None)
        self.entry = asked.agent or str(ctx.service("entry"))
        self.warnings: list[str] = []

    def goal(self) -> str:
        goal = self.asked.goal.strip()
        if BRACED.search(goal):
            raise StandingError("the goal is asked without this chat, so it can't name what is held here",
                                fix="write it as a question that says all it needs")
        if typed := sorted(written_numbers(goal, self.ctx.display) - self.own):
            raise StandingError(f"{typed[0]:g} in the goal is not the person's own number",
                                fix="ask for the figure instead of giving it")
        return goal

    def trigger(self) -> Trigger:
        asked = self.asked
        if isinstance(asked, Following) and asked.when == "updates":
            return trigger_of({"kind": "updates", "names": asked.follow, "feed": asked.feed}, self.standing.kinds)
        if asked.when == "schedule":
            return ScheduleTrigger(schedule=_schedule(asked, self.timezone))
        if asked.when == "once":
            if not asked.date:
                raise StandingError("say in `date` when, as the person said it")
            now = self.standing.now().astimezone(zone(self.timezone))
            return OnceTrigger(at=moment_of(asked.date, asked.at, now, self.calendar))
        return self._watching()

    def _watching(self) -> Trigger:
        asked = self.asked
        if not asked.watch:
            raise StandingError("name in `watch` the held figure or list, as {p1.count} or {p1.rows}")
        found = resolve(asked.watch, self.ctx.results)
        if found is None:
            raise StandingError(unresolved_reason(asked.watch, self.ctx.results))
        if found.is_list is (asked.when == "line"):
            raise StandingError(f"{{{found.ref}}} is {'a list' if found.is_list else 'no list'}",
                                fix="use new_rows for a list and line for one figure")
        recipe = recipe_of(asked.watch, self.ctx, team_tools(self.standing.keystone.builder, self.entry))
        self.warnings += [f"It always reads with the date {day}." for day in recipe.dates]
        if asked.when == "new_rows":
            return ListTrigger(rows=recipe, **self._look())
        if (asked.above is None) == (asked.below is None):
            raise StandingError("give the line in `above` or in `below`, one of them")
        line = self._line(asked.above if asked.above is not None else asked.below)
        up = asked.above is not None
        crosses = {"above": line if up else None, "below": None if up else line}
        look = self._look()
        own = (kind.for_line(recipe, unit=found.unit, every=look.get("look"), **crosses)
               for kind in self.standing.kinds.values())
        return next((t for t in own if t is not None), None) or BandTrigger(
            figure=recipe, unit=found.unit, **crosses, **look)

    def _look(self) -> dict[str, Any]:
        return {"look": _schedule(self.asked, self.timezone)} if self.asked.every else {}

    def _line(self, given: float | str | None) -> float:
        """The line itself is the person's own number, or one that is held."""
        if isinstance(given, str) and not re.fullmatch(r"-?[\d.]+", given.strip()):
            found = resolve(given, self.ctx.results)
            if found is None or not is_number(found.value):
                raise StandingError(f"'{given}' is no held number", fix="give the person's own number")
            return float(found.value)
        line = float(given or 0)
        if line not in self.own:
            raise StandingError(f"the person did not say {line:g}", fix="ask them where the line is")
        return line


class Places(Protocol):
    """The person's channels (`keystone.channels`), where the app has them."""

    async def named(self, person: Principal, name: str) -> Any: ...

    async def put(self, person: Principal, thread: str, channel: str | None) -> None: ...


async def _place(channels: Places | None, person: Principal, name: str | None) -> str | None:
    if not name:
        return None
    found = await channels.named(person, name) if channels else None
    if found is None:
        raise StandingError(f"there is no channel '{name}'",
                            fix="leave `channel` out, or have the person make it first")
    return str(found.id)


def _replaced(jobs: Sequence[StandingAgent], name: str, instead_of: str | None) -> StandingAgent | None:
    """The job that a new one takes the place of. One of the same name is not made beside it: that is how a reminder
    that is only moved comes to stand twice."""
    def called(name: str) -> StandingAgent | None:
        there = [job for job in jobs if job.name.casefold() == name.strip().casefold()]
        return max(there, key=lambda job: job.created_at, default=None)

    if instead_of:
        if (old := called(instead_of)) is None:
            raise StandingError(f"there is no job “{instead_of}” to replace",
                                fix=f"there are: {', '.join(job.name for job in jobs) or 'none'}")
        return old
    if called(name) is not None:
        raise StandingError(f"a job “{name}” stands already", fix=(
            "to move or change it, give its name in `instead_of`; if both are wanted, give this one another name"))
    return None


def _beside(jobs: Sequence[StandingAgent]) -> list[str]:
    """What stands beside a new one, so that nobody says of an old one that it is gone."""
    names = ", ".join(f"“{job.name}”" for job in sorted(jobs, key=lambda job: job.created_at, reverse=True)[:3])
    return [f"There still run: {names}. If this was to be one of them, changed or with another name, delete that one "
            "with change_work now."] if names else []


def _makes(standing: Standing, ctx: RunContext) -> bool:
    """Whether the agent can make one for the person here."""
    spec = standing.keystone.agents[ctx.frame.agent]
    return MAKE_AGENT in {*spec.directs, *spec.tool_names()} - {*(ctx.service(WITHHELD) or ())}


def propose_tool(standing: Standing) -> BaseTool:
    form: type[Proposal] = Following if standing.feeds else Proposal
    at_once, more = standing.config.from_chat == "allow", dict[str, Any]()
    if at_once:
        more["asked_for"] = (bool, Field(default=False, description=(
            "true: the person asked for this themselves, and it runs from now on; false: it is your idea, and waits "
            "for their yes")))
        more["instead_of"] = (str | None, Field(default=None, description=(
            "the name of a job that stands and that this one replaces (\"make that tomorrow at 8\"): it goes when "
            "this one runs")))
    if steps := standing.keystone.builder.depths:
        more["depth"] = (str | None, Field(default=None, description=(
            f"how deep it works each time, one of: {', '.join(steps)}. Only when the person asks for more or less")))
    if more:
        form = create_model("Asked", __base__=form, **more)

    async def propose_standing_agent(runtime: Runtime, **fields: Any) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        asked = form.model_validate({k: v for k, v in fields.items() if v is not None})
        keeps_watch = asked.tell == "changes" and asked.when != "once" and getattr(asked, "asked_for", True)
        if keeps_watch and _makes(standing, ctx):
            return refused(f"Not proposed: to keep watch over something is the job of an agent. Call {MAKE_AGENT}: it "
                           "takes the same times and lines, and stays with it")
        work = Proposing(standing, ctx, runtime, asked)
        channels: Places | None = standing.keystone.services.get("channels")
        try:
            if standing.config.from_chat == "never":
                raise StandingError("agents set nothing up here", fix="tell the person where they can do so themselves")
            goal, trigger = work.goal(), work.trigger()
            place = await _place(channels, ctx.principal, asked.channel)
            jobs = [job for job in await standing.every(ctx.principal) if job.state != "done" and not job.by_code]
            old = _replaced(jobs, asked.name, getattr(asked, "instead_of", None)) if at_once else None
            made = await standing.propose(ctx.principal, {
                "name": asked.name, "goal": goal, "entry": work.entry, "trigger": kept_trigger(trigger),
                "tell": asked.tell, "asks": asked.asks, "depth": asked.depth}, asked_in=ctx.thread_id,
                warnings=work.warnings)
            if channels is not None and place is not None:
                await channels.put(ctx.principal, thread_key(ctx.principal, made.chat), place)
            if at_once and getattr(asked, "asked_for", False) and not made.asks:
                made = await standing.confirm(ctx.principal, made.id)
            if old is not None and made.state == "on":
                await standing.remove(ctx.principal, old.id)
                made = made.model_copy(update={"warnings": [*made.warnings, f"The old “{old.name}” is deleted."]})
            elif made.state == "on":
                made = made.model_copy(update={"warnings": [*made.warnings, *_beside(jobs)]})
        except KeystoneError as exc:
            return refused(f"Not proposed: {exc.advice}")
        return proposed(ctx, made, standing.words(made), PROPOSE_STANDING, [asked.watch] if asked.watch else [])

    tool = StructuredTool.from_function(
        coroutine=propose_standing_agent, name=PROPOSE_STANDING, args_schema=with_runtime(form),
        response_format="content_and_artifact",
        description="Propose something that runs by itself later: a check at set times, a reminder, or a watch on a "
                    "figure or list you hold. Use it when the person asks to be told, reminded or kept up to date. To "
                    "watch a figure or list, read it first. If you have make_agent, what has to be watched is the job "
                    "of an agent: use that instead. " + (
                        "What they asked for runs at once (`asked_for`); an idea of yours waits for their yes."
                        if at_once else "The person confirms it; you can't.")
                    + (f" What can be followed with `updates`: {', '.join(standing.feeds)}." if standing.feeds else ""))
    return with_meta(tool, kind="keystone", holds=True, needs_person=True, does="arranges")


def proposed(ctx: RunContext, made: StandingAgent, runs: str, tool: str, derived_from: Sequence[str] = ()
             ) -> tuple[str, dict[str, Any]]:
    """A proposal as it is held, told to the person's app and shown to the agent that made it with `tool`."""
    result = hold(ctx, {"title": made.name, "kind": made.kind, "runs": runs, "told": told_when(made.tell)},
                  kind="standing", source=tool, args={"standing": made.id, "run": ctx.run_id}, lists={},
                  derived_from=derived_from)
    ctx.emit("standing.proposed", standing={"id": made.id, "title": made.name, "kind": made.kind,
                                            "runs": runs, "ref": result.id})
    if made.state == "on":
        return view_of(ctx, result, note=" ".join([
            "It runs from now on, as the person asked, and they see it with your answer. Say in a sentence what it "
            "does, when, and that they hear from you then.", *made.warnings]))
    return view_of(ctx, result, note=" ".join([
        "A proposal, shown to the person with your answer: nothing runs until they confirm it there. Say what it "
        "would do and when, and that it waits for them to confirm. Don't say that it is set up.", *made.warnings]))


def told_when(tell: str) -> str:
    return "each time" if tell == "always" else "when something moved"
