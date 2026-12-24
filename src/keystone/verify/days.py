"""Days as people write them: which held day a text means, and whether the weekday beside a day is its own."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from datetime import date

from keystone.core.daynames import DayNames, read_names
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.periods import day_of
from keystone.core.references import BRACED, resolve
from keystone.core.weekdays import weekday
from keystone.verify.held import ISO_DAY, Held

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = r"(?P<month{n}>jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.?"
_DAY = r"(?P<day{n}>\d{{1,2}})(?:st|nd|rd|th)?"
_WITH_WEEKDAY = re.compile(
    r"\b(?P<weekday>mon|tue|wed|thu|fri|sat|sun)(?:s|nes|rs?|ur)?(?:day)?\.?,?\s+(?:the\s+)?(?:"
    r"(?P<iso>\d{4}-\d{2}-\d{2})"
    rf"|{_DAY.format(n=1)}\s+(?:of\s+)?{_MONTH.format(n=1)}(?:,?\s+(?P<year1>\d{{4}}))?"
    rf"|{_MONTH.format(n=2)}\s+{_DAY.format(n=2)}(?:,?\s+(?P<year2>\d{{4}}))?)(?![\w])", re.IGNORECASE)


def held_days(held: Held) -> set[date]:
    return {day for there in held.texts for iso in ISO_DAY.findall(there) if (day := day_of(iso)) is not None}


def _month(word: str, known: Iterable[DayNames] = ()) -> int | None:
    if (named := next((n for names in known for name, n in names.months if name == word.casefold()), None)) is not None:
        return named
    return MONTHS.index(word[:3].lower()) + 1 if word[:3].lower() in MONTHS else None


def is_known(words: str, days: Collection[date], display: Display = DEFAULT_DISPLAY) -> bool:
    """Whether each day that `words` name is among `days`: "Thu 31 Dec", "21 to 22 December 2026", "31/12/2026"."""
    if (iso := day_of(words)) is not None:
        return iso in days
    names = read_names(display)
    month = next((m for w in re.findall(r"[^\W\d_]+", words) if (m := _month(w, names)) is not None), None)
    numbers = [int(n) for n in re.findall(r"\d+", words)]
    years = {n for n in numbers if n > 31}
    of_them = [d for d in days if (month is None or d.month == month) and (not years or d.year in years)]
    return all(any(n == d.day or (month is None and n in (d.month, d.year % 100)) for d in of_them)
               for n in numbers if n <= 31)


def wrong_weekdays(text: str, held: Held, now: date) -> Iterator[tuple[str, str]]:
    """Each day written with a weekday that isn't its own, and which one is. A day without its year is a held one of
    that date, or else the nearest."""
    def as_day(match: re.Match[str]) -> str:
        found = resolve(match.group(1), held.results)
        said = found.value if found is not None else None  # a moment is another day in another time zone: left alone
        return said if isinstance(said, str) and ISO_DAY.fullmatch(said) else match.group(0)

    text = BRACED.sub(as_day, text)
    for match in _WITH_WEEKDAY.finditer(text):
        days = _meant(match, held, now)
        if days and all(weekday(d)[:3] != match["weekday"].lower() for d in days):
            yield match.group(0).rstrip("., "), f"{days[0].isoformat()} is a {days[0]:%A}"
    for names in read_names(held.display):
        for match in re.finditer(names.pattern(one=True), text, re.IGNORECASE):
            days = _on(_month(match["month"], [names]), int(match["day"]), match["year"], held, now)
            if days and all(d.isoweekday() != dict(names.weekdays)[match["weekday"].casefold()] for d in days):
                yield match.group(0).rstrip("., "), f"{days[0].isoformat()} is a {days[0]:%A}"


def _meant(match: re.Match[str], held: Held, now: date) -> list[date]:
    if match["iso"]:
        return [day] if (day := day_of(match["iso"])) is not None else []
    n = 1 if match["day1"] else 2
    return _on(_month(match[f"month{n}"]), int(match[f"day{n}"]), match[f"year{n}"], held, now)


def _on(month: int | None, day_of_month: int, year: str | None, held: Held, now: date) -> list[date]:
    if not year and (there := sorted(d for d in held_days(held) if (d.month, d.day) == (month, day_of_month))):
        return there
    possible = []
    for candidate in [int(year)] if year else (now.year - 1, now.year, now.year + 1):
        try:
            possible.append(date(candidate, month or 0, day_of_month))
        except ValueError:  # no such day in that year
            continue
    return sorted(possible, key=lambda d: abs(d - now))[:1]
