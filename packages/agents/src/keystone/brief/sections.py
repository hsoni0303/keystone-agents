"""What each section of a brief is read from: the places where these things live already, as they stand now."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple
from zoneinfo import ZoneInfo

from keystone.agents.reply import Reply
from keystone.agents.unattended import Unattended
from keystone.brief.config import OwnSection
from keystone.brief.parts import Item, Part, in_line
from keystone.core.connectors import Event
from keystone.core.dates import day_and_month
from keystone.core.display import AS_OF, DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.plugins import build_impl, called
from keystone.core.principal import Principal, public_thread
from keystone.core.results import utcnow
from keystone.core.words import phrase
from keystone.standing.comparing import Figures, baseline, is_new, moved, read_figures
from keystone.storage.notices import SAID, Notice
from keystone.verify.render import not_checked

if TYPE_CHECKING:
    from keystone.agents import Keystone

MOST_READ = 200
ALL_DAY, SINCE = phrase("All day"), phrase("{what} (since {day})")
SHORT = "This is one part of a short brief for the morning: answer in three sentences at most."


class Look(NamedTuple):
    """What a brief is about."""

    since: datetime
    """When the last one was, or a day ago."""
    now: datetime
    zone: ZoneInfo
    """The person's own."""
    names: tuple[str, ...] = ()
    """The sections this brief has."""
    read: Mapping[str, Figures] = {}
    """What the answer of each section with `only_changed` rested on when they last had it."""
    display: Display = DEFAULT_DISPLAY
    preferences: Mapping[str, Any] = {}
    """What the person set, by name, the project's own settings too."""


class Answered(NamedTuple):
    """A section that an agent wrote."""

    part: Part
    read: Figures
    same: bool
    """Whether it says nothing that the one before it did not."""


Found = Sequence[Item] | Answered | str | None
Source = Callable[[Principal, Look], Awaitable[Found]]


def ours(keystone: Keystone) -> dict[str, tuple[str, Source]]:
    """keystone's own sections that can be read here: the feature each belongs to, and how. What waits for a person is
    known to a server, which adds it (`Briefs.sources`)."""
    services = keystone.services

    async def notices(person: Principal, look: Look, *, standing: bool) -> list[Notice]:
        found = await services["notices"].page(person, standing=standing, unseen=True, limit=MOST_READ)
        return [n for n in found if n.at >= look.since and n.kind != "brief" and (n.kind == "standing") == standing]

    async def happened(person: Principal, look: Look) -> list[Item]:
        return [_item(n, n.line(look.display)) for n in await notices(person, look, standing=False) if not n.waits]

    async def standing(person: Principal, look: Look) -> list[Item]:
        return [_item(n, f"{in_line(n.title)}: {in_line(first_of(n.text))}")
                for n in await notices(person, look, standing=True)]

    async def due(person: Principal, look: Look) -> list[Item]:
        day = look.now.astimezone(look.zone).date()
        return [Item(text=_since(in_line(t.title), t.due, look.display) if t.due < day else in_line(t.title),
                     kind="todo", id=t.id) for t in await services["todos"].live(person)
                if t.state == "open" and t.due is not None and t.due <= day]

    async def calendar(person: Principal, look: Look) -> list[Item]:
        first = datetime.combine(look.now.astimezone(look.zone).date(), time(), look.zone)
        end = datetime.combine(first.date() + timedelta(days=1), time(), look.zone)
        connectors = services["connectors"]
        found = await connectors.events(await connectors.connected(person, "calendar"), first, end)
        return [Item(text=in_line(_event(e, look)), kind="event", id=e.id) for _, e in found if e.end > look.now]

    return {"due": ("todos", due), "calendar": ("calendar", calendar), "happened": ("notices", happened),
            "standing": ("standing", standing)}


def _event(event: Event, look: Look) -> str:
    at = look.display.say(ALL_DAY) if event.all_day else event.start.astimezone(look.zone).strftime(
        look.display.time_format)
    return f"{at} {event.title}" + (f" ({event.place})" if event.place else "")


def _since(title: str, due: date, display: Display) -> str:
    return display.say(SINCE, what=title, day=day_and_month(due, display))


def first_of(text: str) -> str:
    """What an answer begins with, before its tables and notes."""
    return text.strip().partition("\n\n")[0]


def _item(notice: Notice, text: str) -> Item:
    return Item(text=in_line(text), kind=notice.kind, id=public_thread(notice.about), thread_id=notice.chat)


def waiting(read: Callable[[Principal], Awaitable[Sequence[Any]]]) -> Source:
    """What waits for the person (`GET /waiting`). An item of the list that is due has its place among those."""

    async def found(person: Principal, look: Look) -> list[Item]:
        return [Item(text=f"{in_line(w.title)}: {look.display.say(SAID.get(f'{w.kind}.{w.what}', SAID[w.what]))}",
                     kind=w.kind, id=w.id)
                for w in await read(person) if not (w.what == "due" and "due" in look.names)]

    return found


def own(keystone: Keystone, name: str, section: OwnSection) -> Source:
    """A section of the project's own, read as the person."""
    if section.code is not None:
        return _by_code(build_impl(section.code))

    async def asked(person: Principal, look: Look) -> Answered:
        ctx = Unattended(since=utcnow(), why=SHORT).apply(keystone.context(person))
        reply = await keystone.ask(str(section.ask), agent=section.agent, context=ctx)
        if reply.is_waiting or not reply.text.strip():
            raise KeystoneError("it gave no answer")
        part = Part(name=name, title=section.title, text=_opening(reply, ctx.display), whole=reply.text.strip())
        if not section.only_changed:
            return Answered(part, {}, same=False)
        before, cited = look.read.get(name, {}), list(reply.figures)
        now = await asyncio.to_thread(read_figures, ctx, cited)
        same = bool(before and now) and not moved(before, now, ctx.display) and not is_new(ctx, before, now, cited)
        return Answered(part, baseline(before, now, told=not same), same)

    return asked


def _opening(reply: Reply, display: Display) -> str:
    """What an answer says first, and how far it can be relied on; its tables and notes stay in the whole of it."""
    data, final = reply.data, reply.final or {}
    said = [data["summary"]] if data.get("summary") else []
    said += [f"- {line}" for line in data.get("findings") or data.get("points") or []]
    if not said:
        return reply.text.strip()
    notes = [f"_{display.say(AS_OF, final['data_as_of'])}_"] if final.get("data_as_of") else []
    notes += [not_checked(reply.doubts, display)] if reply.doubts else []
    return "\n".join([*said, *notes])


def _by_code(function: Callable[..., Any]) -> Source:
    async def read(person: Principal, look: Look) -> Found:
        said = await called(function, person, look)
        return [Item(text=in_line(str(line))) for line in said] if isinstance(said, list | tuple) else said

    return read
