"""`period`: words to dates by code, on the pack's fiscal calendar, up to the day the data stops. The model names a
period as the person did and never works a date out: it is bad at it, and a wrong date makes every figure wrong."""

from __future__ import annotations

import calendar as cal
import re
from datetime import date, timedelta
from typing import Any

from langchain_core.tools import BaseTool
from text_to_num import alpha2digit

from keystone.core.clock import today
from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.pack import Calendar, calendar_of
from keystone.core.references import bare, find_result, resolve
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, own_tool
from keystone.core.weekdays import WEEKDAYS
from keystone.tools.meta import register_tool
from keystone.tools.windows import (
    Shift,
    Window,
    between,
    fiscal_quarter,
    fiscal_year,
    last,
    month,
    months,
    one_day,
    quarter_of,
    stepped,
)

MONTHS = {name.lower(): i for names in (cal.month_name, cal.month_abbr) for i, name in enumerate(names) if name} | {
    "sept": 9}
_TO_DATE = {"ytd": "year", "year to date": "year", "qtd": "quarter", "quarter to date": "quarter", "mtd": "month",
            "month to date": "month", "wtd": "week", "week to date": "week"}
_STEP = {"this": 0, "current": 0, "next": 1, "last": -1, "previous": -1, "prior": -1}
_FY = r"(?:fy|fiscal year|financial year)"
_FIX = ("say e.g. 'last month', 'Q3 2025', 'FY2026', 'March 2026', 'last 30 days', 'since 1 March 2026', 'ytd', or two "
        "dates: '2026-01-01 to 2026-01-31'")


def _iso(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise KeystoneError(f"there is no day {text}", fix="check the date") from None


def _year(text: str) -> int:
    year = int(text)
    return year + 2000 if year < 100 else year


def _fiscal(text: str, calendar: Calendar) -> int:
    """The fiscal year a name says: '2026' by the pack's own way of naming, '2025-26' whatever that is."""
    m = re.fullmatch(r"'?(\d{4}|\d{2})(?:\s*[-/]\s*(\d{4}|\d{2}))?", text)
    if m is None:
        raise KeystoneError(f"can't read '{text}' as a fiscal year", fix=_FIX)
    first = _year(m.group(1))
    if m.group(2) is None:
        return first
    if calendar.fiscal_year_start_month == 1 or _year(m.group(2)[-2:]) % 100 != (first + 1) % 100:
        raise KeystoneError(f"'{text}' is not one fiscal year here", fix="say e.g. 'FY2026', or two dates")
    return first + (calendar.fiscal_year_named_by == "end")


def _stated(text: str, anchor: date, year: int | None = None) -> Window | None:
    """A day or a month written out: 2026-03-01, 1 March 2026, March 1, 2026, March 2026, March."""
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return one_day(_iso(text))
    if m := re.fullmatch(r"(\d{4})-(\d\d)", text):
        return month(int(m.group(1)), _iso(f"{text}-01").month)
    parts = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|,|\bof\b", " ", text).split()
    named = [p for p in parts if p in MONTHS]
    numbers = [int(p) for p in parts if p.isdigit()]
    if len(named) != 1 or len(named) + len(numbers) != len(parts) or len(numbers) > 2:
        return None
    number = MONTHS[named[0]]
    years = [n for n in numbers if n > 31]
    day = [n for n in numbers if n <= 31]
    if len(years) > 1 or len(day) > 1:
        return None
    which = years[0] if years else year or anchor.year - (number > anchor.month)
    return one_day(_iso(f"{which:04d}-{number:02d}-{day[0]:02d}")) if day else month(which, number)


def _range(text: str, anchor: date) -> Window | None:
    m = re.fullmatch(r"(?:from |between )?(.+?)\s*(?: to | until | and |\.\.|–| - )\s*(.+)", text)
    if m is None:
        return None
    end = _stated(m.group(2), anchor)
    start = _stated(m.group(1), anchor, end.end.year if end else None)
    if start is None or end is None:
        return None
    if start.start > end.end:
        raise KeystoneError(f"'{text}' ends before it starts", fix="give the earlier date first, each with its year")
    return between(start.start, end.end, f"{start.label} to {end.label}")


def _relative(t: str, anchor: date, calendar: Calendar) -> Window | None:
    if t in ("today", "yesterday", "tomorrow"):
        return stepped("day", {"today": 0, "yesterday": -1, "tomorrow": 1}[t], anchor, calendar)
    if t in _TO_DATE:
        return stepped(_TO_DATE[t], 0, anchor, calendar).until(anchor)
    if m := re.fullmatch(rf"({'|'.join(_STEP)}) (?:fiscal |financial )?(week|month|quarter|year)"
                         r"(?: (?:so far|to date))?", t):
        return stepped(m.group(2), _STEP[m.group(1)], anchor, calendar)
    if m := re.fullmatch(r"(?:last|past|previous|prior) (\d+) (day|week|month|quarter|year)s?", t):
        n = int(m.group(1))
        if not 1 <= n <= 3660:
            raise KeystoneError(f"can't go back {n} {m.group(2)}s", fix=_FIX)
        if m.group(2) != "quarter":
            return last(n, m.group(2), anchor)
        first = stepped("quarter", -n, anchor, calendar)
        return months(first.start, 3 * n, f"the {n} whole quarters before this one, from {first.label}")
    return None


def _fiscal_period(t: str, anchor: date, calendar: Calendar) -> Window | None:
    if m := re.fullmatch(rf"(q|h)([1-4])(?:\s*(?:of\s*)?{_FY}?\s*('?\d[\d\-/ ]*))?", t):
        name = _fiscal(m.group(3).strip(), calendar) if m.group(3) else quarter_of(anchor, calendar)[0]
        number = int(m.group(2))
        if m.group(1) == "q":
            return fiscal_quarter(name, number, calendar)
        if number <= 2:
            half = fiscal_quarter(name, 2 * number - 1, calendar)
            return months(half.start, 6, half.label.replace(f"Q{2 * number - 1}", f"H{number}"))
    if m := re.fullmatch(rf"{_FY}\s*('?\d[\d\-/ ]*)", t):
        return fiscal_year(_fiscal(m.group(1).strip(), calendar), calendar)
    if re.fullmatch(r"\d{4}\s*[-/]\s*\d{2}", t) and calendar.fiscal_year_start_month > 1 and int(t[-2:]) > 12:
        return fiscal_year(_fiscal(t, calendar), calendar)
    if re.fullmatch(r"\d{4}", t):
        return months(date(int(t), 1, 1), 12, t)
    return None


def parse(text: str, anchor: date, calendar: Calendar | None = None) -> Window:
    """The whole window words name, counted from `anchor`."""
    calendar = calendar or Calendar()
    t = re.sub(r"\s+", " ", alpha2digit(text.lower().strip().strip("."), "en")).removeprefix("the ")
    if t.startswith("since ") and (start := _stated(t[6:], anchor)) is not None:
        if start.start > anchor:
            raise KeystoneError(f"{start.label} is after {anchor.isoformat()}", fix="check the year")
        return between(start.start, anchor, f"since {start.label}")
    found = _relative(t, anchor, calendar) or _fiscal_period(t, anchor, calendar) or \
        _stated(t, anchor) or _range(t, anchor)
    if found is None:
        raise KeystoneError(f"can't read '{text}' as a period", fix=_FIX)
    return found


def day_of(words: str, today: date, calendar: Calendar | None = None) -> date:
    """The day that words name, counted from `today`: `friday`, `tomorrow`, `in 3 days`, `1 March`. A weekday, and a day
    without its year, is the next one to come."""
    said = re.sub(r"^(on|next|this|the|by) ", "", alpha2digit(" ".join(words.lower().split()), "en"))
    if m := re.fullmatch(r"in (?:an?|(\d+)) (day|week)s?", said):
        return today + timedelta(**{f"{m.group(2)}s": int(m.group(1) or 1)})
    if said in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(said) - today.weekday() - 1) % 7 + 1)
    day = parse(said, today, calendar).start
    if day < today and not re.search(r"\d{4}", said):
        day = parse(f"{said} {today.year + 1}", today, calendar).start
    return day


def _anchor(ctx: RunContext, given: str | None) -> tuple[date, str]:
    """The day a period is counted from, and what day that is."""
    if not given:
        return today(ctx), "today"
    ref = bare(given)
    if re.fullmatch(r"\d{4}-\d\d-\d\d", ref):
        return _iso(ref), "the day given"
    held = find_result(ref, ctx.results)
    if held is not None and held[0].id == ref and held[0].fresh_at is not None:
        return held[0].fresh_at.date(), f"the day the data of {{{ref}}} stops"
    found = resolve(ref, ctx.results)
    if found is None or not re.match(r"\d{4}-\d\d-\d\d", str(found.value)):
        raise KeystoneError(f"{{{ref}}} is no date", fix="give a held date by its reference, or leave anchor out")
    return _iso(str(found.value)[:10]), f"the date in {{{ref}}}"


def _basis(window: Window, anchor: date, what: str) -> str:
    said = f"counted from {what}, {anchor.isoformat()}"
    if window.whole_end:
        return f"{said}; the whole of it ends {window.whole_end.isoformat()}"
    if window.start > anchor:
        return f"{said}; it hasn't begun, so nothing has happened in it yet"
    return said


@register_tool("period")
def period_tool() -> BaseTool:
    async def period(description: str, runtime: Runtime, shift: Shift = "none",
                     anchor: str | None = None) -> tuple[str, dict[str, Any]]:
        """Turn words into a date window by code; never work dates out yourself. Say the period as the person did: 'last
        month', 'Q3 2025', 'FY2026', 'last 30 days', 'this month', 'since 1 March 2026', 'March to May 2026'. A period
        still running ends today; its whole end is `ends`. To compare: shift='previous' gives the one before it (for
        a month so far, the same days of the month before), 'year_ago' the same one a year earlier. When the data stops
        before today, give the day it stops as `anchor`: a held date's reference, or the id of the result. Use the
        result's from and to as tool arguments."""
        ctx = current(runtime)
        try:
            day, what = _anchor(ctx, anchor)
            window = parse(description, day, calendar_of(ctx.pack)).until(day).shifted(shift)
        except (KeystoneError, ValueError, OverflowError) as exc:
            return refused(f"{exc}. {getattr(exc, 'fix', '') or ''}")
        value: dict[str, Any] = {"from": window.start.isoformat(), "to": window.end.isoformat(), "label": window.label,
                                 "days": window.days}
        if window.whole_end:
            value["ends"] = window.whole_end.isoformat()
        basis = _basis(window, day, what)
        result = hold(ctx, value, kind="period", source="period", lists={}, meanings={"label": basis},
                      args={"description": description, "shift": shift, **({"anchor": anchor} if anchor else {})},
                      units={"from": "date", "to": "date", "ends": "date", "days": "days"})
        return view_of(ctx, result)

    return own_tool(period, holds=True)
