"""Days in words, said the project's own way (`display.words`)."""

from __future__ import annotations

from datetime import date

from keystone.core.daynames import DAY, MONTH_NAMES, WEEKDAY_NAMES
from keystone.core.display import Display
from keystone.core.words import phrase

WEEKDAY = phrase("{weekday} {day}")


def day_and_month(day: date, display: Display) -> str:
    """As `21 December`."""
    return display.say(DAY, day=day.day, month=display.say(MONTH_NAMES[day.month - 1]))


def weekday_and_day(day: date, display: Display) -> str:
    """As `Monday 21 December`."""
    return display.say(WEEKDAY, weekday=display.say(WEEKDAY_NAMES[day.weekday()]), day=day_and_month(day, display))
