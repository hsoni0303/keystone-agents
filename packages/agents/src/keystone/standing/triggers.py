"""When a standing agent runs. A trigger is checked by code alone: it reads what it watches with the same tool and
arguments as before, as the person, and no model is called until it fires. Your own trigger is a subclass of `Trigger`:
its fields are its settings, and `check` says what it saw."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, ClassVar, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from keystone.core.daynames import written
from keystone.core.display import DEFAULT_DISPLAY, Display, figure, moment
from keystone.core.pack import Pack, calendar_of
from keystone.core.principal import Principal
from keystone.core.references import Resolved, is_whole
from keystone.core.standing import Cause, Schedule, StandingError
from keystone.core.standing.schedule import DAY_NAMES
from keystone.core.strict import Strict
from keystone.core.tooling import problems_said
from keystone.core.units import is_number
from keystone.core.weekdays import weekday
from keystone.core.words import phrase
from keystone.standing.recipes import Recipe, list_key

MOST_ROWS = 5000
ROWS_NAMED = 20
RUNS, ASKED_FOR = phrase("It runs {when}."), phrase("It was asked for {when}.")
WAS_DUE = phrase("It was due on {} and begins only now.")
LEFT_OUT = phrase("It was left out this time, as it is too late for it. {was_due}")
LATE, TOO_LATE = timedelta(minutes=15), timedelta(hours=12)
"""From when on a run says that it is late, and when `late: by_age` leaves it out."""
ONCE = phrase("once, on {day}, {when}")
CROSSES, NEW_ROWS = phrase("when {what} goes {line}, looked at {when}"), \
    phrase("when {what} has new entries, looked at {when}")
ABOVE, BELOW = phrase("above {}"), phrase("below {}")
BEYOND, WAS = phrase("{what} is {now}, {line}"), phrase("{said} (it was {before}).")
ALREADY = phrase("{said} already: you are told when it goes there again")
ONE_NEW, SOME_NEW = phrase("{what} has a new entry: {named}."), phrase("{what} has {n} new entries: {named}.")
MANY_NEW = phrase("{what} has {n} new entries: {named} and {more} more.")


class Look(BaseModel):
    """One look of a trigger."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    now: datetime
    seen: dict[str, Any] = Field(default_factory=dict)
    """What it kept when it last looked; empty at the first look."""
    due: datetime | None = None
    """When this look was due: earlier than now where nobody could make it in time."""
    first: bool = False
    """It was just set up: this look is what later ones are compared with."""
    read: Callable[[Recipe], Awaitable[Resolved]]
    """Reads a held figure or list again, as the person."""
    person: Callable[[], Awaitable[Principal]] | None = None
    """Who it works for, signed in; it raises when they are signed out."""
    services: Mapping[str, Any] = Field(default_factory=dict)
    """The Keystone's parts by name, for a trigger that watches one of them."""
    display: Display = DEFAULT_DISPLAY
    pack: Pack | None = None

    def next(self, every: Schedule) -> datetime:
        """When it is due next, on the project's working days."""
        return calendar_of(self.pack).next(every, self.now)


class Seen(BaseModel):
    """What a look brought."""

    next_at: datetime | None
    """When to look again; None: never."""
    seen: dict[str, Any] = Field(default_factory=dict)
    fired: Cause | None = None
    """Why the agent is to run now."""
    left_out: str | None = None
    """Why it does not run this time, as its person is told."""
    note: str | None = None
    """What the person should know when they set it up."""


class Trigger(Strict):

    kind: ClassVar[str]
    catches_up: ClassVar[bool] = False
    """After a pause of everything it goes on from what it last saw, and so tells what happened meanwhile."""
    waits: ClassVar[bool] = False
    """It has no next look of its own: something wakes it, and until then it is on."""

    @classmethod
    def for_line(cls, figure: Recipe, *, unit: str | None, above: float | None, below: float | None,
                 every: Schedule | None) -> Trigger | None:
        """Your own trigger for a line asked for in a chat ("tell me when it goes above 2,500"), where it suits this
        figure better than a look now and then. None: it is a `BandTrigger`."""
        return None

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        """When it runs, as its person reads it."""
        raise NotImplementedError

    async def check(self, look: Look) -> Seen:
        raise NotImplementedError

    def every(self) -> Schedule | None:
        """How often it looks, for the limit on that."""
        return None

    def recipes(self) -> list[Recipe]:
        """What it reads."""
        return []


def was_due_on(look: Look) -> str:
    """For a run that begins late, when it was due; empty for one in time."""
    if look.due is None or look.now - look.due < LATE:
        return ""
    return look.display.say(WAS_DUE, moment(look.due, "datetime", look.display))


class ScheduleTrigger(Trigger):
    """At set times."""

    kind = "schedule"
    schedule: Schedule
    late: Literal["run", "by_age"] = "run"
    """What becomes of a run nobody could begin in time: `run` it once when it can be, or `by_age`: leave it out when
    it is more than twelve hours late, or nearer to the next one than to its own time."""

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return self.schedule.words(display)

    def every(self) -> Schedule:
        return self.schedule

    async def check(self, look: Look) -> Seen:
        again = look.next(self.schedule)
        if look.first:
            return Seen(next_at=again)
        late = look.now - look.due if look.due is not None else timedelta(0)
        was_due = was_due_on(look)
        if self.late == "by_age" and (late > TOO_LATE or late > again - look.now):
            return Seen(next_at=again, left_out=look.display.say(LEFT_OUT, was_due=was_due))
        return Seen(next_at=again, fired=Cause(
            kind=self.kind, words=f"{look.display.say(RUNS, when=self.words(look.display))} {was_due}".strip()))


class OnceTrigger(Trigger):
    """One time: a reminder, or something to do later."""

    kind = "once"
    at: AwareDatetime

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return display.say(ONCE, day=display.say(DAY_NAMES[weekday(self.at)]),
                           when=written(self.at, display.datetime_format, display).strip())

    async def check(self, look: Look) -> Seen:
        if look.first and self.at <= look.now:
            raise StandingError("that time has passed", fix="give one that is still to come")
        if self.at > look.now:
            return Seen(next_at=self.at)
        said = f"{look.display.say(ASKED_FOR, when=self.words(look.display))} {was_due_on(look)}".strip()
        return Seen(next_at=None, fired=Cause(kind=self.kind, words=said))


HOURLY = Schedule(every="minutes", minutes=60)


class BandTrigger(Trigger):
    """A figure crosses a line. It fires once for each crossing: again only after the figure was back."""

    kind = "band"
    figure: Recipe
    unit: str | None = None
    above: float | None = None
    below: float | None = None
    look: Schedule = HOURLY

    @model_validator(mode="after")
    def _one_line(self) -> BandTrigger:
        if (self.above is None) == (self.below is None):
            raise ValueError("give `above` or `below`, and one of them only")
        return self

    def _line(self, display: Display = DEFAULT_DISPLAY) -> str:
        side, line = (ABOVE, self.above) if self.above is not None else (BELOW, self.below)
        return display.say(side, figure(line, self.unit, display))

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return display.say(CROSSES, what=self.figure.words(), line=self._line(display), when=self.look.words(display))

    def every(self) -> Schedule:
        return self.look

    def recipes(self) -> list[Recipe]:
        return [self.figure]

    async def check(self, look: Look) -> Seen:
        found = await look.read(self.figure)
        if not is_number(found.value):
            raise StandingError(f"{self.figure.what} is no number now ({found.value})", fix="watch another figure")
        beyond = found.value > self.above if self.above is not None else found.value < float(self.below or 0)
        shown = figure(found.value, found.unit, look.display)
        said = look.display.say(BEYOND, what=self.figure.what, now=shown, line=self._line(look.display))
        seen = Seen(next_at=look.next(self.look), seen={"beyond": beyond, "value": found.value})
        if look.first:
            return seen.model_copy(update={"note": look.display.say(ALREADY, said=said) if beyond else None})
        if beyond and not look.seen.get("beyond"):
            before = figure(look.seen.get("value"), found.unit, look.display)
            return seen.model_copy(update={"fired": Cause(
                kind=self.kind, words=look.display.say(WAS, said=said, before=before),
                facts={"what": self.figure.what, "now": shown, "before": before,
                       "way": "up" if self.above is not None else "down"})})
        return seen


class ListTrigger(Trigger):
    """A list gets new rows. A row is the same one as before when its key is; a list without a key goes by whole
    rows."""

    kind = "list_change"
    rows: Recipe
    key: str | None = None
    look: Schedule = HOURLY

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return display.say(NEW_ROWS, what=self.rows.words(), when=self.look.words(display))

    def every(self) -> Schedule:
        return self.look

    def recipes(self) -> list[Recipe]:
        return [self.rows]

    async def check(self, look: Look) -> Seen:
        found = await look.read(self.rows)
        rows = found.value
        if not isinstance(rows, list):
            raise StandingError(f"{self.rows.what} is no list now", fix="watch another list")
        if not is_whole(found):
            raise StandingError(f"{self.rows.what} comes back cut, so new entries can't be told from old ones",
                                fix="watch a narrower list")
        if len(rows) > MOST_ROWS:
            raise StandingError(f"{self.rows.what} has {len(rows)} entries, and at most {MOST_ROWS} can be watched",
                                fix="watch a narrower list")
        key = look.seen["key"] if look.seen.get("rows") else self.key or list_key(found, rows, found.path, look.pack)
        stamped = _stamps(rows, key)
        seen = Seen(next_at=look.next(self.look), seen={"key": key, "rows": list(stamped)})
        new = [row for stamp, row in stamped.items() if stamp not in set(look.seen.get("rows", ()))]
        if look.first or not new:
            return seen
        named = [_named(row, key) for row in new[:ROWS_NAMED]]
        said = ONE_NEW if len(new) == 1 else MANY_NEW if len(new) > ROWS_NAMED else SOME_NEW
        return seen.model_copy(update={"fired": Cause(
            kind=self.kind, words=look.display.say(said, what=self.rows.what, n=len(new), named="; ".join(named),
                                                   more=len(new) - ROWS_NAMED),
            facts={"what": self.rows.what, "new": len(new), "named": named})})


def _stamps(rows: list[Any], key: str | None) -> dict[str, Any]:
    """Each row under what it is known by; of rows alike in that, the second and later are told apart by number."""
    found: dict[str, Any] = {}
    for row in rows:
        known = row.get(key) if key and isinstance(row, dict) else row
        stamp = hashlib.sha256(json.dumps(known, sort_keys=True, default=str).encode()).hexdigest()[:16]
        n = 1
        while (one := f"{stamp}#{n}") in found:
            n += 1
        found[one] = row
    return found


def _named(row: Any, key: str | None) -> str:
    if isinstance(row, dict):
        return str(row[key]) if key and key in row else ", ".join(str(v) for v in list(row.values())[:3])
    return str(row)


TRIGGERS = "triggers"
"""The service with the triggers that other parts of the Keystone bring, by kind."""
OURS: dict[str, type[Trigger]] = {t.kind: t for t in (ScheduleTrigger, OnceTrigger, BandTrigger, ListTrigger)}


def trigger_of(kept: Mapping[str, Any], kinds: Mapping[str, type[Trigger]]) -> Trigger:
    """The trigger of a record: its `kind` and that kind's settings."""
    settings = {k: v for k, v in kept.items() if k != "kind"}
    kind = kinds.get(str(kept.get("kind")))
    if kind is None:
        raise StandingError(f"there is no trigger '{kept.get('kind')}'", fix=f"use one of: {', '.join(kinds)}")
    try:
        return kind.model_validate(settings)
    except ValidationError as exc:
        raise StandingError(f"the trigger can't be used: {problems_said(exc, 'the trigger')}") from exc


def kept_trigger(trigger: Trigger) -> dict[str, Any]:
    return {"kind": trigger.kind, **trigger.model_dump(mode="json", exclude_none=True)}
