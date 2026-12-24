"""The days of the week by name, and which of them are working days."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from typing import Literal, get_args

Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS: tuple[Weekday, ...] = get_args(Weekday)
WEEKEND: tuple[Weekday, ...] = ("saturday", "sunday")
"""Where no calendar says otherwise (`weekend` in a pack's `calendar.yaml`)."""


def weekday(day: date) -> Weekday:
    return WEEKDAYS[day.weekday()]


def is_workday(day: date, weekend: Collection[Weekday] = WEEKEND) -> bool:
    return weekday(day) not in weekend
