"""When something happens again: at set times of set days in one time zone, or every so many minutes.

A set time keeps its place on the wall clock over a change to or from summer time. One that a change leaves out happens
as much later as the clock was moved, and one that comes twice happens the first time."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from datetime import UTC, date, datetime, time, timedelta
from functools import cached_property
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.weekdays import WEEKDAYS, WEEKEND, Weekday, is_workday, weekday
from keystone.core.words import phrase

Every = Literal["day", "workday", "week", "month", "minutes"]
LOOK_AHEAD_DAYS = 62
"""Every schedule has a day within two months."""
EVERY_MINUTE, EVERY_MINUTES = phrase("every minute"), phrase("every {} minutes")
EVERY_HOUR, EVERY_HOURS = phrase("every hour"), phrase("every {} hours")
EVERY_DAY, EVERY_WORKDAY = phrase("every day at {times} ({zone})"), phrase("every workday at {times} ({zone})")
EVERY_WEEK = phrase("every {days} at {times} ({zone})")
EVERY_MONTH = phrase("every month on day {day} at {times} ({zone})")
EVERY_MONTHS_END = phrase("every last day of the month at {times} ({zone})")
BOTH = phrase("{} and {}")
DAY_NAMES: dict[Weekday, str] = {
    "monday": phrase("Monday"), "tuesday": phrase("Tuesday"), "wednesday": phrase("Wednesday"),
    "thursday": phrase("Thursday"), "friday": phrase("Friday"), "saturday": phrase("Saturday"),
    "sunday": phrase("Sunday")}


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError) as exc:
        raise KeystoneError(f"there is no time zone '{name}'", fix="name one as Europe/London") from exc


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    every: Every = Field(description="`day`, `workday` (every day but the weekend), `week`, `month`, or `minutes`")
    at: tuple[time, ...] = Field(default=(time(8),), description="the times of the day, as 08:00")
    on: tuple[Weekday, ...] = Field(default=(), description="the days of a week")
    day: int | Literal["last"] | None = Field(default=None, description=(
        "the day of a month, or `last`; a month without that day has it on its last"))
    minutes: int | None = Field(default=None, gt=0, description="how many, for `minutes`")
    timezone: str = "UTC"

    @field_validator("at", "on", mode="before")
    @classmethod
    def _one_or_more(cls, value: Any) -> Any:
        return [value] if isinstance(value, str | time) else value

    @field_validator("at")
    @classmethod
    def _in_order(cls, value: tuple[time, ...]) -> tuple[time, ...]:
        if not value or any(t.tzinfo is not None for t in value):
            raise ValueError("name one or more times of the day without a zone, as 08:00")
        return tuple(sorted({t.replace(second=0, microsecond=0) for t in value}))

    @field_validator("timezone")
    @classmethod
    def _known(cls, value: str) -> str:
        try:
            return zone(value).key
        except KeystoneError as exc:
            raise ValueError(exc.message) from exc

    @model_validator(mode="after")
    def _whole(self) -> Schedule:
        for name, every in (("on", "week"), ("day", "month"), ("minutes", "minutes")):
            if bool(getattr(self, name)) != (self.every == every):
                raise ValueError(f"a schedule of every {every} needs `{name}`, and no other has it")
        if isinstance(self.day, int) and not 1 <= self.day <= 31:
            raise ValueError("a day of a month is 1 to 31, or `last`")
        return self

    @cached_property
    def _zone(self) -> ZoneInfo:
        return zone(self.timezone)

    def next(self, after: datetime, weekend: Collection[Weekday] = WEEKEND,
             closed: Callable[[date], bool] = lambda _: False) -> datetime:
        """The first moment later than `after`; a workday is none of the `weekend` and not `closed`."""
        if self.minutes is not None:
            step = self.minutes * 60
            return datetime.fromtimestamp((int(after.timestamp()) // step + 1) * step, UTC)
        found = next((moment for moment in self._moments(after.astimezone(self._zone).date(), weekend, closed)
                      if moment > after), None)
        if found is None:
            raise KeystoneError(f"every day of the next {LOOK_AHEAD_DAYS} is closed",
                                fix="look at `closed` in calendar.yaml")
        return found

    def _moments(self, first: date, weekend: Collection[Weekday], closed: Callable[[date], bool]
                 ) -> Iterator[datetime]:
        for day in (first + timedelta(days=n) for n in range(LOOK_AHEAD_DAYS)):
            if self._has(day, weekend) and not (self.every == "workday" and closed(day)):
                yield from sorted(datetime.combine(day, t, self._zone).astimezone(UTC) for t in self.at)

    def _has(self, day: date, weekend: Collection[Weekday]) -> bool:
        if self.every == "month":
            last = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            return day.day == (last.day if self.day == "last" else min(int(self.day or 1), last.day))
        if self.every == "week":
            return weekday(day) in self.on
        return self.every == "day" or is_workday(day, weekend)

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        """As a person reads it: "every Monday at 08:00 (Europe/London)"."""
        if self.minutes is not None and self.minutes % 60 == 0:
            return display.say(EVERY_HOUR) if self.minutes == 60 else display.say(EVERY_HOURS, self.minutes // 60)
        if self.minutes is not None:
            return display.say(EVERY_MINUTE) if self.minutes == 1 else display.say(EVERY_MINUTES, self.minutes)
        said = {"times": _joined([f"{t:%H:%M}" for t in self.at], display), "zone": self.timezone}
        if self.every == "week":
            days = _joined([display.say(DAY_NAMES[d]) for d in WEEKDAYS if d in self.on], display)
            return display.say(EVERY_WEEK, days=days, **said)
        if self.every == "month":
            return display.say(EVERY_MONTHS_END, **said) if self.day == "last" else \
                display.say(EVERY_MONTH, day=self.day, **said)
        return display.say(EVERY_DAY if self.every == "day" else EVERY_WORKDAY, **said)


def _joined(words: list[str], display: Display) -> str:
    return display.say(BOTH, ", ".join(words[:-1]), words[-1]) if len(words) > 1 else words[0]
