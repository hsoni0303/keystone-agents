"""Windows of dates: how a month, a week, a fiscal quarter or a run of days steps back, is cut at the day the data
stops, and is named. The arithmetic behind the `period` tool; reading words is in `period.py`."""

from __future__ import annotations

import calendar as cal
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

from keystone.core.pack import Calendar
from keystone.core.weekdays import WEEKDAYS

Shift = Literal["none", "previous", "year_ago"]
Unit = Literal["day", "week", "month"]
_NAMES = {("week", 1): "week", ("month", 1): "month", ("month", 3): "quarter", ("month", 12): "year"}


def month_end(d: date) -> date:
    return d.replace(day=cal.monthrange(d.year, d.month)[1])


def add_months(d: date, months: int, *, keep_end: bool = False) -> date:
    """`d` moved by months; a day the month doesn't have becomes its last. `keep_end`: a month's end stays one."""
    year, month = divmod(d.year * 12 + d.month - 1 + months, 12)
    first = date(year, month + 1, 1)
    last = month_end(first)
    return last if keep_end and d == month_end(d) else first.replace(day=min(d.day, last.day))


@dataclass(frozen=True)
class Window:
    """Both ends are in it. `size` counts its `unit`s: how far a step back goes."""

    start: date
    end: date
    label: str
    unit: Unit = "day"
    size: int = 0
    to_date: bool = False
    whole_end: date | None = None
    """The last day of the whole period, when the window is cut before it."""

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def until(self, day: date) -> Window:
        """The part up to `day`: what has figures, when they stop there. A period that starts later stays whole."""
        if self.end <= day or self.start > day:
            return self
        return replace(self, end=day, label=f"{self.label} to date", to_date=True, whole_end=self.end)

    def _back(self, d: date, steps: int) -> date:
        if self.unit == "month":
            return add_months(d, -steps, keep_end=True)
        return d - timedelta(days=steps * (7 if self.unit == "week" else 1))

    def shifted(self, shift: Shift) -> Window:
        if shift == "none":
            return self
        size = self.size or self.days
        if shift == "year_ago":
            return self._year_ago()
        if self.to_date:
            # so far this month, against the same days of the month before; never against the whole of it
            name = _NAMES.get((self.unit, size), "period")
            return replace(self, start=self._back(self.start, size), end=self._back(self.end, size), whole_end=None,
                           label=f"the same days of the {name} before ({self.label})")
        name = _NAMES.get((self.unit, size), "day" if size == 1 else "period")
        return replace(self, start=self._back(self.start, size), end=self.start - timedelta(days=1), whole_end=None,
                       label=f"the {name} before {self.label}")

    def _year_ago(self) -> Window:
        label = f"{self.label}, a year earlier"
        if self.unit == "week":  # 52 weeks: the same weekdays
            return replace(self, start=self.start - timedelta(weeks=52), end=self.end - timedelta(weeks=52),
                           whole_end=None, label=label)
        if self.unit == "month":
            return replace(self, start=add_months(self.start, -12), end=add_months(self.end, -12, keep_end=True),
                           whole_end=None, label=label)
        end = add_months(self.end, -12)  # a run of days keeps its length
        return replace(self, start=end - timedelta(days=self.days - 1), end=end, whole_end=None, label=label)


def one_day(d: date) -> Window:
    return Window(d, d, d.isoformat(), "day", 1)


def months(start: date, count: int, label: str) -> Window:
    """`count` whole months from the month `start` is in."""
    first = start.replace(day=1)
    return Window(first, add_months(first, count) - timedelta(days=1), label, "month", count)


def month(year: int, number: int) -> Window:
    return months(date(year, number, 1), 1, f"{cal.month_name[number]} {year}")


def week(d: date, calendar: Calendar) -> Window:
    start = d - timedelta(days=(d.weekday() - WEEKDAYS.index(calendar.week_start)) % 7)
    return Window(start, start + timedelta(days=6), f"week of {start.isoformat()}", "week", 1)


def between(start: date, end: date, label: str) -> Window:
    """Stated dates. Whole months step back by months, anything else by days."""
    if start.day == 1 and end == month_end(end):
        return months(start, (end.year - start.year) * 12 + end.month - start.month + 1, label)
    return Window(start, end, label, "day", (end - start).days + 1)


def last(n: int, unit: str, anchor: date) -> Window:
    """The `n` days, weeks, months or years up to and with `anchor`."""
    label = f"last {n} {unit}{'s' if n > 1 else ''} to {anchor.isoformat()}"
    if unit in ("day", "week"):
        size = n * (7 if unit == "week" else 1)
        return Window(anchor - timedelta(days=size - 1), anchor, label, "day", size)
    size = n * (12 if unit == "year" else 1)
    if anchor == month_end(anchor):
        return months(add_months(anchor.replace(day=1), 1 - size), size, label)
    return Window(add_months(anchor, -size) + timedelta(days=1), anchor, label, "month", size)


# --- the fiscal calendar ---

def fiscal_year_of(d: date, calendar: Calendar) -> int:
    first = d.year if d.month >= calendar.fiscal_year_start_month else d.year - 1
    return first + _named_after(calendar)


def _named_after(calendar: Calendar) -> int:
    """Years between the one a fiscal year starts in and the one it is named by."""
    return int(calendar.fiscal_year_start_month > 1 and calendar.fiscal_year_named_by == "end")


def fiscal_year(name: int, calendar: Calendar) -> Window:
    start = date(name - _named_after(calendar), calendar.fiscal_year_start_month, 1)
    return months(start, 12, f"FY{name}" if calendar.fiscal_year_start_month > 1 else str(name))


def fiscal_quarter(name: int, number: int, calendar: Calendar) -> Window:
    label = f"Q{number} FY{name}" if calendar.fiscal_year_start_month > 1 else f"Q{number} {name}"
    return months(add_months(fiscal_year(name, calendar).start, 3 * (number - 1)), 3, label)


def quarter_of(d: date, calendar: Calendar) -> tuple[int, int]:
    return fiscal_year_of(d, calendar), (d.month - calendar.fiscal_year_start_month) % 12 // 3 + 1


def stepped(unit: str, step: int, anchor: date, calendar: Calendar) -> Window:
    """The day, week, month, fiscal quarter or fiscal year `step` away from the one `anchor` is in."""
    if unit == "day":
        return one_day(anchor + timedelta(days=step))
    if unit == "week":
        return week(anchor + timedelta(weeks=step), calendar)
    if unit == "month":
        moved = add_months(anchor.replace(day=1), step)
        return month(moved.year, moved.month)
    if unit == "quarter":
        name, number = quarter_of(anchor, calendar)
        index = name * 4 + number - 1 + step
        return fiscal_quarter(index // 4, index % 4 + 1, calendar)
    return fiscal_year(fiscal_year_of(anchor, calendar) + step, calendar)
