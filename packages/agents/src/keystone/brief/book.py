"""The briefs of a Keystone: who wants one, when, and with what; and the writing of it when its time has come."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from keystone.brief.config import BriefConfig
from keystone.brief.parts import Brief, Part
from keystone.brief.sections import Answered, Look, Source, ours, own
from keystone.brief.tool import brief_tool
from keystone.core.errors import KeystoneError, NotFoundError, Problem, setting_problem, told
from keystone.core.pack import calendar_of
from keystone.core.plugins import import_object
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.standing import Figure, Schedule
from keystone.core.strict import Strict
from keystone.core.words import phrase
from keystone.standing.comparing import Figures
from keystone.storage import Due
from keystone.timetable import Next, Timetable
from keystone.tools import MORNING_BRIEF

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.brief")
BRIEF = "brief"
A_DAY = timedelta(days=1)
SIGNED_OUT = phrase("you are signed out: sign in, and the next one has it")
TOO_LONG = phrase("it took too long")


class Wish(Strict):
    """How a person wants it; what is not given stays, or is as the project has it."""

    at: time | None = None
    every: Literal["day", "workday"] | None = None
    empty: Literal["nothing", "line"] | None = None
    """What comes on a day with nothing to say: nothing at all (the default), or one line that says so."""


class Kept(BaseModel):
    """What is kept of a person's brief."""

    at: time
    every: Literal["day", "workday"]
    empty: Literal["nothing", "line"] = "nothing"
    without: list[str] = Field(default_factory=list)
    """The sections they don't want."""
    since: datetime | None = None
    """When the last one was written, told or not."""
    day: date | None = None
    """The last day that had one."""
    last: Brief | None = None
    """The last one they were told."""
    read: dict[str, dict[str, Figure]] = Field(default_factory=dict)
    """What the answer of each section with `only_changed` rested on when they last had it."""


class Briefs:
    def __init__(self, keystone: Keystone, config: BriefConfig | Mapping[str, Any] | None = None) -> None:
        """`config`: the project's `brief:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(BriefConfig, "brief", keystone.project, config)
        self.sources: dict[str, tuple[str, Source]] = ours(keystone)
        """How keystone's own sections are read, each with the feature it belongs to."""
        self.own = {name: own(keystone, name, section) for name, section in self.config.own.items()}
        self.may: Callable[[Principal, str], bool] = lambda person, feature: feature == BRIEF or bool(
            keystone.services.get("connectors" if feature == "calendar" else feature))
        """Whether a person may use a feature now."""
        self.timetable: Timetable = keystone.service("timetable", Timetable)
        self.timetable.on(BRIEF, self._write_due)
        self.timetable.on_settings.append(self._plan_anew)
        keystone.services[BRIEF] = self
        if self.given:
            keystone.builder.defined_tools.setdefault(MORNING_BRIEF, brief_tool(self))
            keystone.builder.forget()

    def __bool__(self) -> bool:
        return self.keystone.features.brief and self.given and bool(self.keystone.services.get("notices"))

    # what people do

    async def of(self, person: Principal) -> tuple[Kept | None, datetime | None]:
        """Their brief as they want it, and when the next one comes; (None, None) when they want none."""
        due = await self.timetable.planned(person, BRIEF)
        return (Kept.model_validate(due.data), due.at) if due is not None else (None, None)

    async def want(self, person: Principal, wish: Wish | Mapping[str, Any] | None = None) -> None:
        """They want one from now on, or want it otherwise."""
        asked = wish if isinstance(wish, Wish) else Wish.model_validate(dict(wish or {}))
        changes = asked.model_dump(exclude_none=True)
        await self._change(person, lambda kept: (kept or self.first()).model_copy(update=changes))

    async def section(self, person: Principal, name: str, *, wanted: bool) -> None:
        """Whether a section is in their next ones."""
        if name not in self.config.named():
            raise NotFoundError(f"there is no section '{name}' in the brief",
                                fix=f"there are: {', '.join(self.config.named())}")

        def marked(kept: Kept | None) -> Kept:
            if kept is None:
                raise NotFoundError("you have no brief", fix="ask for one first")
            rest = [n for n in kept.without if n != name]
            return kept.model_copy(update={"without": rest if wanted else [*rest, name]})

        await self._change(person, marked)

    async def stop(self, person: Principal) -> None:
        await self.timetable.plan(person, BRIEF, lambda _: None)

    async def write(self, person: Principal) -> Brief:
        """One as it would be now, without telling anybody."""
        kept, _ = await self.of(person)
        brief, _ = await self._written(person, kept or self.first(), away=False)
        return brief

    def first(self) -> Kept:
        """As somebody has it who names nothing."""
        return Kept(at=self.config.at, every=self.config.every)

    async def _change(self, person: Principal, rule: Callable[[Kept | None], Kept]) -> None:
        zone = await self.timetable.zone(person)

        def planned(there: Due | None) -> tuple[datetime | None, dict[str, Any]]:
            kept = rule(Kept.model_validate(there.data) if there is not None else None)
            return self._next(kept, zone), kept.model_dump(mode="json")

        await self.timetable.plan(person, BRIEF, planned)

    async def _plan_anew(self, person: Principal) -> None:
        """They may live by another clock now."""
        if await self.timetable.planned(person, BRIEF) is not None:
            await self.want(person)

    def _next(self, kept: Kept, zone: Any) -> datetime:
        """One a day at most, whatever they change about its time."""
        now = self.timetable.now()
        done = datetime.combine(kept.day + A_DAY, time(), zone) - timedelta(seconds=1) if kept.day else now
        return calendar_of(self.keystone.pack).next(
            Schedule(every=kept.every, at=(kept.at,), timezone=zone.key), max(now, done))

    # writing one

    async def _write_due(self, due: Due) -> Next:
        kept, now = Kept.model_validate(due.data), self.timetable.now()
        person, signed_in = await self.timetable.known(due)
        zone = await self.timetable.zone(person)
        day, brief, read = now.astimezone(zone).date(), None, kept.read
        late = due.at is None or due.at.astimezone(zone).date() != day
        if self and not late and kept.day != day and self.may(person, BRIEF):
            brief, read = await self._written(person, kept, away=not signed_in)
            display = self.keystone.display
            if brief.parts or kept.empty == "line":
                await self.keystone.services["notices"].tell(
                    person, BRIEF, BRIEF, BRIEF, brief.title(display), day, text=brief.text(display), at=now)

        def then(there: Due | None) -> tuple[datetime | None, dict[str, Any]] | None:
            if there is None:
                return None
            after = Kept.model_validate(there.data)
            if brief is not None:
                after = after.model_copy(update={"since": now, "day": day, "read": read} | (
                    {"last": brief} if brief.parts else {}))
            return self._next(after, zone), after.model_dump(mode="json")

        return then

    async def _written(self, person: Principal, kept: Kept, *, away: bool) -> tuple[Brief, dict[str, Figures]]:
        """The brief, and what its answers rested on, for the next one. `away`: nobody can be signed in as them."""
        now, zone, display = self.timetable.now(), await self.timetable.zone(person), self.keystone.display
        titles = {name: title for name, title in self.config.named(display).items() if name not in kept.without}
        preferences = self.keystone.services.get("preferences")
        look = Look(since=kept.since or now - A_DAY, now=now, zone=zone, names=tuple(titles), read=kept.read,
                    display=display, preferences=await preferences.of(person) if preferences else {})
        found = await asyncio.gather(*(
            self._part(name, title, person, look, away=away) for name, title in titles.items()))
        parts = [f if isinstance(f, Part) else f.part for f in found if isinstance(f, Part) or not f.same]
        return (Brief(day=now.astimezone(zone).date(), at=now, parts=[p for p in parts if p.says]),
                kept.read | {f.part.name: f.read for f in found if isinstance(f, Answered) and f.read})

    async def _part(self, name: str, title: str, person: Principal, look: Look, *, away: bool) -> Part | Answered:
        """One section. That it fails is said in its place, and takes nothing from the others."""
        part = Part(name=name, title=title)
        if name not in self.own and (name not in self.sources or not self.may(person, self.sources[name][0])):
            return part
        if name in self.own and away:
            return part.model_copy(update={"failed": look.display.say(SIGNED_OUT)})
        source = self.own[name] if name in self.own else self.sources[name][1]
        try:
            async with asyncio.timeout(self.config.seconds):
                found = await source(person, look)
        except TimeoutError:
            return part.model_copy(update={"failed": look.display.say(TOO_LONG)})
        except Exception as exc:
            log.warning("the section %s of a brief could not be read", name, exc_info=exc)
            return part.model_copy(update={"failed": told(exc)[1]})
        if isinstance(found, Answered):
            return found
        if isinstance(found, str) or not found:
            return part.model_copy(update={"text": (found or "").strip()} if isinstance(found, str) else {})
        most = self.config.lines
        return part.model_copy(update={"items": list(found[:most]), "more": max(0, len(found) - most)})


def brief_problems(keystone: Keystone) -> list[Problem]:
    """What is wrong with a project's `brief:`."""
    config, given = settings_of(BriefConfig, "brief", keystone.project)
    if not given or not keystone.features.brief:
        return []
    found = []
    for name, section in config.own.items():
        if section.agent is not None and section.agent not in keystone.agents:
            found.append(setting_problem(f"brief.own.{name}", f"'{section.agent}' is no agent here",
                                         f"name one of: {', '.join(sorted(keystone.agents))}"))
        try:
            _ = import_object(section.code.impl) if section.code is not None else None
        except KeystoneError as exc:
            found.append(setting_problem(f"brief.own.{name}", exc.message, exc.fix or "check the import path"))
    if keystone.project is not None and "notices" not in keystone.project.sections:
        found.append(setting_problem("brief.notices", "a brief is told as a notice, and the project has no `notices:`",
                                     "add `notices: {}`"))
    return found
