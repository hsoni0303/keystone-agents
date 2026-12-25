"""`propose_standing_agent`: an agent in a chat drafts a standing agent ("check this every Monday"). It is a proposal:
what it watches is named by reference to what is held, code works out the times and reads it once, and nothing runs
until the person confirms it (G10)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field, ValidationError
from text_to_num import alpha2digit

from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.pack import Calendar, calendar_of
from keystone.core.principal import Principal, thread_key
from keystone.core.references import BRACED, resolve, unresolved_reason
from keystone.core.run import RunContext, current
from keystone.core.standing import Schedule, StandingAgent, StandingError, Weekday, zone
from keystone.core.tooling import Runtime, messages_of, problems_said, with_meta, with_runtime
from keystone.core.units import is_number
from keystone.standing.recipes import recipe_of, team_tools
from keystone.standing.triggers import BandTrigger, ListTrigger, OnceTrigger, ScheduleTrigger, Trigger, kept_trigger
from keystone.tools import PROPOSE_STANDING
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
    channel: str | None = Field(default=None, description=(
        "the name of the person's channel it reports into, only when they named one"))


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
        return now + timedelta(**{f"{m.group(2)}s": int(m.group(1) or 1)})
    day = day_of(words, now.date(), calendar)
    hour, minute = map(int, _times(times)[0].split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)


class _Proposing:
    """One call of the tool, being read."""

    def __init__(self, standing: Standing, ctx: RunContext, runtime: Any, asked: Proposal) -> None:
        self.standing, self.ctx, self.asked = standing, ctx, asked
        self.calendar = calendar_of(ctx.pack)
        self.timezone = ctx.principal.timezone or self.calendar.timezone
        self.own = allowed_numbers(ctx, messages_of(runtime), (), None)
        self.entry = str(ctx.service("entry"))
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
        return BandTrigger(figure=recipe, unit=found.unit, **{"above" if asked.above is not None else "below": line},
                           **self._look())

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


def propose_tool(standing: Standing) -> BaseTool:
    async def propose_standing_agent(runtime: Runtime, **fields: Any) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        asked = Proposal.model_validate({k: v for k, v in fields.items() if v is not None})
        work = _Proposing(standing, ctx, runtime, asked)
        channels: Places | None = standing.keystone.services.get("channels")
        try:
            goal, trigger = work.goal(), work.trigger()
            place = await _place(channels, ctx.principal, asked.channel)
            made = await standing.propose(ctx.principal, {
                "name": asked.name, "goal": goal, "entry": work.entry, "trigger": kept_trigger(trigger),
                "tell": asked.tell}, asked_in=ctx.thread_id, warnings=work.warnings)
            if channels is not None and place is not None:
                await channels.put(ctx.principal, thread_key(ctx.principal, made.chat), place)
        except KeystoneError as exc:
            return refused(f"Not proposed: {exc.advice}")
        return proposed(ctx, made, trigger, PROPOSE_STANDING, [asked.watch] if asked.watch else [])

    tool = StructuredTool.from_function(
        coroutine=propose_standing_agent, name=PROPOSE_STANDING, args_schema=with_runtime(Proposal),
        response_format="content_and_artifact",
        description="Propose something that runs by itself later: a check at set times, a reminder, or a watch on a "
                    "figure or list you hold. Use it when the person asks to be told, reminded or kept up to date. To "
                    "watch a figure or list, read it first. The person confirms it; you can't.")
    return with_meta(tool, kind="keystone", holds=True, needs_person=True)


def proposed(ctx: RunContext, made: StandingAgent, trigger: Trigger, tool: str, derived_from: Sequence[str] = ()
             ) -> tuple[str, dict[str, Any]]:
    """A proposal as it is held, told to the person's app and shown to the agent that made it with `tool`."""
    runs = trigger.words(ctx.display)
    result = hold(ctx, {"title": made.name, "kind": made.kind, "runs": runs, "told": _told(made.tell)},
                  kind="standing", source=tool, args={"standing": made.id, "run": ctx.run_id}, lists={},
                  derived_from=derived_from)
    ctx.emit("standing.proposed", standing={"id": made.id, "title": made.name, "kind": made.kind,
                                            "runs": runs, "ref": result.id})
    return view_of(ctx, result, note=" ".join([
        "A proposal, shown to the person with your answer: nothing runs until they confirm it there. Say what it "
        "would do and when, and that it waits for them to confirm. Don't say that it is set up.", *made.warnings]))


def _told(tell: str) -> str:
    return "each time" if tell == "always" else "when something moved"
