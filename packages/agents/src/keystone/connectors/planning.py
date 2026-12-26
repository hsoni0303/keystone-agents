"""`calendar_events`, `free_times` and `draft_event`: what an agent does with the person's own calendar. It reads and
writes drafts; an event is made, and its guests invited, by the person."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, cast

from langchain_core.tools import BaseTool
from pydantic import Field, ValidationError

from keystone.connectors.config import WorkingHours
from keystone.connectors.mailing import Account
from keystone.connectors.protocols import Calendar
from keystone.connectors.when import own_time, span, time_of
from keystone.connectors.writing import Writing, not_drafted
from keystone.core.clock import own_zone
from keystone.core.connectors import Busy, Connection, ConnectorError, EventContent
from keystone.core.display import Display
from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.pack import calendar_of
from keystone.core.references import resolve
from keystone.core.results import ListInfo, utcnow
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, own_tool
from keystone.core.weekdays import WEEKEND, Weekday, is_workday
from keystone.core.words import phrase
from keystone.tools import CALENDAR_EVENTS, DRAFT_EVENT, FREE_TIMES
from keystone.verify.typed import Quoted

if TYPE_CHECKING:
    from keystone.connectors.book import Connectors

TIMES_OFFERED = 8
MINUTES = 30
"""How long a meeting takes when nobody says."""
THEY, CLASH = phrase("The person"), phrase("{} has something else at that time.")
Span = tuple[datetime, datetime]


def calendar_tools(connectors: Connectors) -> list[BaseTool]:
    return [make(connectors) for make in (_events, _free, _draft)]


def _window(connectors: Connectors, ctx: RunContext, when: str) -> Span:
    start, end = span(ctx, when, ahead=True)
    most = connectors.config.reading.days
    if end - start > timedelta(days=most, hours=1):  # an hour more, for a change from summer time
        raise ConnectorError(f"one look spans {most} days at most", fix="name fewer days")
    return start, end


def _events(connectors: Connectors) -> BaseTool:
    async def calendar_events(
            when: Annotated[str, Field(description="the days, as the person said it: today, friday, next week, 4 May")],
            runtime: Runtime, account: Account = None) -> tuple[str, dict[str, Any]]:
        ctx, most = current(runtime), connectors.config.reading.events
        try:
            start, end = _window(connectors, ctx, when)
            found = await connectors.events(await connectors.offering(ctx.principal, "calendar", account), start, end)
        except KeystoneError as exc:
            return refused(f"Can't look: {exc.advice}")
        zone = own_zone(ctx)
        rows = [{"title": e.title, "start": own_time(e.start, zone), "end": own_time(e.end, zone), "all_day": e.all_day,
                 "place": e.place or None, "organizer": e.organizer or None, "guests": e.guests, "note": e.note or None,
                 "busy": e.busy, "account": c.account} for c, e in found[:most]]
        result = hold(ctx, {"from": own_time(start, zone), "until": own_time(end, zone), "events": rows}, kind="event",
                      source=CALENDAR_EVENTS, args={"when": when}, units={
                          "events.start": "datetime", "events.end": "datetime", "from": "datetime",
                          "until": "datetime"},
                      lists={"events": ListInfo(returned=len(rows), total=len(found), truncated=len(found) > most)})
        return view_of(ctx, result, note="" if rows else "Nothing is in the calendar then.")

    return own_tool(calendar_events, holds=True,
                    description="What is in the person's own calendar on some days.")


async def _busy(connectors: Connectors, own: Sequence[Connection], people: Sequence[str], start: datetime,
                end: datetime) -> list[Busy]:
    """When the person isn't free in any of their calendars, and when the others aren't, as the first can see."""
    async def of(connection: Connection, asked: Sequence[str]) -> list[Busy]:
        return await connectors.reading(connection, lambda it, access: cast(Calendar, it).busy(
            access, connection.account, asked, start, end))

    first, *rest = own
    return [*await of(first, [first.account, *people]), *[b for c in rest for b in await of(c, [c.account])]]


def free_spans(taken: Sequence[Span], start: datetime, end: datetime, length: timedelta, hours: WorkingHours,
               now: datetime, weekend: Collection[Weekday] = WEEKEND) -> list[Span]:
    """Times of that length nobody has taken, within working hours, on the grid and not too soon: the first of each day
    before the second of any."""
    soonest, step = now + timedelta(minutes=hours.lead_minutes), timedelta(minutes=hours.step_minutes)
    by_day: list[list[Span]] = []
    day = start
    while day < end:
        at, close = (datetime.combine(day.date(), t, day.tzinfo) for t in (hours.start, hours.end))
        found: list[Span] = []
        while at + length <= close and (hours.weekends or is_workday(day, weekend)):
            clash = any(a < at + length and b > at for a, b in [*taken, *found])
            if at >= soonest and not clash:
                found.append((at, at + length))
            at += step
        by_day.append(found)
        day += timedelta(days=1)
    turns = [spans[turn] for turn in range(TIMES_OFFERED) for spans in by_day if turn < len(spans)]
    return sorted(turns[:TIMES_OFFERED])


def _free(connectors: Connectors) -> BaseTool:
    async def free_times(
            when: Annotated[str, Field(description="the days to look in, as the person said it: friday, next week")],
            runtime: Runtime,
            minutes: Annotated[int, Field(ge=5, le=480, description="how long it takes")] = MINUTES,
            people: Annotated[list[str] | None, Field(description=(
                "addresses of others who have to be free too, as the person gave them"))] = None,
            account: Account = None) -> tuple[str, dict[str, Any]]:
        ctx, hours = current(runtime), connectors.config.hours
        try:
            start, end = _window(connectors, ctx, when)
            asked = Writing(connectors, ctx, runtime, FREE_TIMES).people(people or [])
            own = await connectors.offering(ctx.principal, "calendar", account)
            busy = await _busy(connectors, own, asked, start, end)
        except KeystoneError as exc:
            return refused(f"Can't look: {exc.advice}")
        found = free_spans([t for b in busy for t in b.times], start, end, timedelta(minutes=minutes), hours, utcnow(),
                           calendar_of(ctx.pack).weekend)
        zone = own_zone(ctx)
        unseen = [b.who for b in busy if b.unknown] + [p for p in people or [] if p not in asked]
        result = hold(ctx, {"minutes": minutes, "times": [
            {"start": own_time(a, zone), "end": own_time(b, zone)} for a, b in found]},
            kind="lookup", source=FREE_TIMES, args={"when": when, "minutes": minutes, "people": list(asked)},
            units={"times.start": "datetime", "times.end": "datetime"}, lists={},
            caveats=[f"The calendar of {', '.join(unseen)} can't be seen: ask them."] if unseen else [])
        return view_of(ctx, result, note=(
            f"Between {hours.start:%H:%M} and {hours.end:%H:%M}. Name one in {DRAFT_EVENT} by its place: "
            f"{result.id}.times[0]." if found else "No such time is free then: look in other days."))

    return own_tool(free_times, holds=True,
                    description="Times at which the person, and others whose calendars they may see, are free to meet.")


def _slot(ctx: RunContext, slot: str | None, day: str | None, at: str | None, minutes: int | None,
          before: Span | None = None) -> Span | None:
    """When it is: a free time that was found, or the day and time the person said; what isn't given is as `before`.
    None when nothing was given."""
    if slot is not None:
        found = resolve(slot, ctx.results)
        value = found.value if found is not None else None
        if not isinstance(value, dict) or not {"start", "end"} <= set(value):
            raise ConnectorError(f"'{slot}' is no time that was found", fix="name one by its place, as j1.times[0]")
        try:
            start = _moment(ctx, value["start"])
            return start, start + timedelta(minutes=minutes) if minutes else _moment(ctx, value["end"])
        except ValueError as exc:  # what stands there may be somebody else's words, so it isn't repeated
            raise ConnectorError(f"'{slot}' holds no time that can be read", fix="give `day` and `at` instead") from exc
    if day is None and at is None:
        return (before[0], before[0] + timedelta(minutes=minutes)) if before and minutes else before
    if day is None or at is None:
        raise ConnectorError("give `day` and `at` together, or a free time in `slot`")
    first, end = span(ctx, day, ahead=True)
    if end - first > timedelta(hours=25):
        raise ConnectorError(f"'{day}' is more than a day")
    start = datetime.combine(first.date(), time_of(at), first.tzinfo)
    if minutes is None and before is not None:
        return start, start + (before[1] - before[0])
    return start, start + timedelta(minutes=minutes or MINUTES)


def _moment(ctx: RunContext, text: Any) -> datetime:
    """A time as a tool wrote it; one without a zone is meant where the person is."""
    found = datetime.fromisoformat(str(text))
    return found if found.tzinfo else found.replace(tzinfo=own_zone(ctx))


def _draft(connectors: Connectors) -> BaseTool:
    async def draft_event(
            runtime: Runtime,
            title: Annotated[str | None, Field(description="what it is, short; guests read it")] = None,
            slot: Annotated[str | None, Field(description="a free time that was found, by its place: j1.times[0]"
                                              )] = None,
            day: Annotated[str | None, Field(description="or the day as the person said it: friday, 4 May")] = None,
            at: Annotated[str | None, Field(description="with `day`: when it starts, as 14:00")] = None,
            minutes: Annotated[int | None, Field(ge=5, le=1440, description="how long it takes")] = None,
            guests: Annotated[list[str] | None, Field(description=(
                "addresses the person gave, exactly as written. Never guess one"))] = None,
            place: Annotated[str | None, Field(description="where it is, if they said")] = None,
            note: Annotated[str | None, Field(description="what guests should know, plain text; figures by reference"
                                              )] = None,
            revises: Annotated[str | None, Field(description=(
                "a draft of this chat to change, as dr1; what you leave out stays"))] = None,
            account: Account = None, quoted_from: Quoted = None) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        try:
            work = Writing(connectors, ctx, runtime, DRAFT_EVENT)
            earlier, before = await work.earlier(revises, EventContent)
            own = await connectors.offering(ctx.principal, "calendar", account)
            connection = await connectors.accounts.get(earlier.owner, earlier.connection) if earlier else own[0]
            connectors.can_send(connection)
            when = _slot(ctx, slot, day, at, minutes, (before.start, before.end) if before else None)
            if when is None or not (title or before):
                raise ConnectorError("an event needs a title and a time")
            if when[0] < utcnow():
                raise ConnectorError("that time has passed", fix="give the day with its year")
            work.may_type(quoted_from, *(t for t in (day, at, before and before.title, before and before.note) if t))
            people = work.people(guests, earlier.known if earlier else ()) if guests is not None else ()
            content = EventContent(
                title=work.words("title", title) if title else before.title if before else "", start=when[0],
                end=when[1], timezone=own_zone(ctx).key,
                place=work.words("place", place) if place else before.place if before else "",
                note=work.words("note", note) if note else before.note if before else "",
                guests=people if guests is not None or before is None else before.guests)
            busy = await _busy(connectors, own, content.people, *when)
            work.notes += _clashes(busy, when, [c.account for c in own], ctx.display)
            return await work.keep(connection, content, earlier)
        except (KeystoneError, ValidationError) as exc:
            return not_drafted(exc)

    return own_tool(draft_event, holds=True, description=(
        "Write an event for the person's calendar: they look at it and put it there, which invites its guests. You "
        "can't do that yourself. Look for a free time first when none was given."))


def _clashes(busy: Sequence[Busy], when: Span, own: Sequence[str], display: Display) -> list[str]:
    taken = [b.who for b in busy if any(a < when[1] and end > when[0] for a, end in b.times)]
    names = [display.say(THEY) if who in own else who for who in taken]
    return [display.say(CLASH, name) for name in dict.fromkeys(names)]
