"""When a person doesn't want to be reached: some hours of each day, and whole days of the week, on their own clock."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from keystone.core.weekdays import WEEKDAYS, weekday

NONE = "none"
"""What a person writes who wants no quiet hours where the project has some."""
_HOURS = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d)")
AHEAD = 9
"""Days looked ahead: a week with one day that isn't quiet ends within them."""


def hours_of(text: str) -> tuple[time, time]:
    """`22:00-07:00` as its two times; a `ValueError` that says what is wrong with it."""
    found = _HOURS.fullmatch(text.strip())
    if found is None:
        raise ValueError("write the hours as `22:00-07:00`")
    h1, m1, h2, m2 = map(int, found.groups())
    if (h1, m1) == (h2, m2):
        raise ValueError("they begin and end at the same time")
    return time(h1, m1), time(h2, m2)


def checked_hours(text: object) -> str:
    """The hours as they are kept."""
    if not isinstance(text, str):
        raise ValueError("write the hours as `22:00-07:00`")
    if text.strip().lower() == NONE:
        return NONE
    start, end = hours_of(text)
    return f"{start:%H:%M}-{end:%H:%M}"


def checked_days(days: list[str]) -> list[str]:
    if set(days) >= set(WEEKDAYS):
        raise ValueError("that is every day: set `notify` to `none` instead")
    return [day for day in WEEKDAYS if day in days]


class Quiet(BaseModel):
    model_config = ConfigDict(frozen=True)

    hours: tuple[time, time] | None = None
    days: frozenset[str] = frozenset()

    def _of(self, day: date, zone: ZoneInfo) -> list[tuple[datetime, datetime]]:
        """The quiet time that begins on a day. The hours keep their place on the wall clock when the clocks change."""
        def at(day: date, moment: time) -> datetime:
            return datetime.combine(day, moment, zone).astimezone(UTC)

        after, found = day + timedelta(days=1), []
        if self.hours is not None:
            start, end = self.hours
            found.append((at(day, start), at(day if end > start else after, end)))
        if weekday(day) in self.days:
            found.append((at(day, time()), at(after, time())))
        return found

    def until(self, now: datetime, zone: ZoneInfo) -> datetime | None:
        """When the quiet time ends that `now` is in; None when it is in none. Two that touch are one."""
        today, moment = now.astimezone(zone).date(), now.astimezone(UTC)
        spans = [span for n in range(-1, AHEAD) for span in self._of(today + timedelta(days=n), zone)]
        while ends := [end for start, end in spans if start <= moment < end]:
            moment = max(ends)
        return moment if moment > now else None
