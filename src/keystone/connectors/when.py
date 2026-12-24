"""Words for days and times to moments, by code. Mail is looked for in days gone by and a calendar in days to come, so
"friday" is another day in each."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from text_to_num import alpha2digit

from keystone.core.clock import own_zone, today
from keystone.core.connectors import ConnectorError
from keystone.core.pack import Calendar, calendar_of
from keystone.core.run import RunContext
from keystone.core.standing import WEEKDAYS
from keystone.tools.period import day_of, parse

_DATED = re.compile(r"\d{4}|\b(last|past|previous|prior|yesterday|since)\b")
_TIME = re.compile(r"(\d{1,2})(?:[:.](\d\d))?\s*(am|pm)?")


def days(words: str, today: date, calendar: Calendar | None = None, *, ahead: bool) -> tuple[date, date]:
    """The first and the last day that words name: `friday`, `last week`, `next 7 days`, `4 to 8 June`."""
    said = alpha2digit(" ".join(words.lower().split()).rstrip("."), "en")
    said = re.sub(r"^(on|the|in the|for) ", "", said)
    if m := re.fullmatch(rf"(last |past |this |next |coming )?({'|'.join(WEEKDAYS)})", said):
        coming = day_of(m.group(2), today) if today.weekday() != WEEKDAYS.index(m.group(2)) else today
        back = (m.group(1) or ("next " if ahead else "last ")) in ("last ", "past ")
        day = coming - timedelta(days=7) if back and coming > today else coming
        return day, day
    if m := re.fullmatch(r"(?:the )?(?:next|coming) (\d+) (day|week)s?", said):
        return today, today + timedelta(**{f"{m.group(2)}s": int(m.group(1))})
    if said.startswith("in "):
        day = day_of(said, today, calendar)
        return day, day
    found = parse(said, today, calendar)
    if ahead and found.end < today and not _DATED.search(said):
        found = parse(f"{said} {today.year}", today, calendar)
        found = found if found.end >= today else parse(f"{said} {today.year + 1}", today, calendar)
    return found.start, found.end


def span(ctx: RunContext, words: str, *, ahead: bool) -> tuple[datetime, datetime]:
    """From the start of the first day that words name to the end of the last, where the person is."""
    zone = own_zone(ctx)
    first, last = days(words, today(ctx), calendar_of(ctx.pack), ahead=ahead)
    return datetime.combine(first, time(), zone), datetime.combine(last + timedelta(days=1), time(), zone)


def time_of(words: str) -> time:
    """`14:00`, `9`, `2 pm`."""
    found = _TIME.fullmatch(words.strip().lower())
    hour, minute = (int(found.group(1)), int(found.group(2) or 0)) if found else (99, 0)
    if found and found.group(3) and 1 <= hour <= 12:
        hour = hour % 12 + (12 if found.group(3) == "pm" else 0)
    if hour > 23 or minute > 59:
        raise ConnectorError(f"'{words}' is no time of the day", fix="give it as 14:00")
    return time(hour, minute)


def own_time(at: datetime, zone: ZoneInfo) -> str:
    """As it is held: where the person is."""
    return at.astimezone(zone).isoformat(timespec="minutes")
