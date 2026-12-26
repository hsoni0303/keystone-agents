"""Months and weekdays by name, in the language of a project (`display.locale`). Its own words (`display.words`) come
first, then the names of Unicode's CLDR where Babel is installed, then English."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, time
from functools import lru_cache
from importlib import import_module
from importlib.util import find_spec
from typing import TYPE_CHECKING, Any, NamedTuple

from keystone.core.words import phrase

if TYPE_CHECKING:
    from keystone.core.display import Display

MONTH_NAMES = (phrase("January"), phrase("February"), phrase("March"), phrase("April"), phrase("May"), phrase("June"),
               phrase("July"), phrase("August"), phrase("September"), phrase("October"), phrase("November"),
               phrase("December"))
SHORT_MONTHS = (phrase("Jan"), phrase("Feb"), phrase("Mar"), phrase("Apr"), phrase("May"), phrase("Jun"), phrase("Jul"),
                phrase("Aug"), phrase("Sep"), phrase("Oct"), phrase("Nov"), phrase("Dec"))
WEEKDAY_NAMES = (phrase("Monday"), phrase("Tuesday"), phrase("Wednesday"), phrase("Thursday"), phrase("Friday"),
                 phrase("Saturday"), phrase("Sunday"))
SHORT_WEEKDAYS = (phrase("Mon"), phrase("Tue"), phrase("Wed"), phrase("Thu"), phrase("Fri"), phrase("Sat"),
                  phrase("Sun"))
DAY = phrase("{day} {month}")
UNTIL = {"de": "bis", "fr": "au", "es": "al", "it": "al", "pt": "a", "nl": "tot", "sv": "till", "da": "til",
         "nb": "til", "pl": "do"}
"""What stands between two days, for which CLDR has a dash only. Days are read in all of these languages: an agent
answers in the one it is asked in, whatever the project's own is."""
MOST_JOINED = 9
"""Days in a row that share a month. Without an end to it, a long list of numbers took a time that grew with its
square."""
_NAMES = frozenset({*MONTH_NAMES, *SHORT_MONTHS, *WEEKDAY_NAMES, *SHORT_WEEKDAYS, DAY})
_NAME = re.compile(r"%[BbAah]")
_HAS_DAY = re.compile(r"%-?[de]")


class Local(NamedTuple):
    """What CLDR says of a language."""

    words: dict[str, str]
    """By the English word, as it stands in a date."""
    alone: dict[str, str]
    """Months without a day beside them: grudzień 2026, but 21 grudnia."""
    links: tuple[str, ...]
    """Words within a date: 21 de diciembre."""
    joins: tuple[str, ...]
    """Words between two days."""


@lru_cache(maxsize=16)
def local(locale: str) -> Local | None:
    """None for English, for a language Babel doesn't know, and without Babel."""
    if is_english(locale) or find_spec("babel") is None:
        return None
    babel: Any = import_module("babel")
    try:
        found = babel.Locale.parse(locale.replace("-", "_"))
    except (babel.UnknownLocaleError, ValueError):
        return None
    months, days = found.months, found.days["format"]
    words = {name: days["wide"][i] for i, name in enumerate(WEEKDAY_NAMES)}
    words |= {name: days["abbreviated"][i] for i, name in enumerate(SHORT_WEEKDAYS)}
    words |= {name: months["format"]["abbreviated"][i] for i, name in enumerate(SHORT_MONTHS, 1)}
    words |= {name: months["format"]["wide"][i] for i, name in enumerate(MONTH_NAMES, 1)}
    # "M月d日" has the month's number, and its name is "12月": the sign after the number belongs to the name
    pattern = re.sub(r"\bM{1,2}[^\W\d_ML]", "MMMM", str(found.datetime_skeletons["MMMMd"].pattern))
    words[DAY] = re.sub(r"'([^']*)'|d+|[ML]+", lambda m: m[1] or ("{day}" if m[0][0] == "d" else "{month}"), pattern)
    said = re.findall(r"'([^']+)'", " ".join(str(found.date_formats[k].pattern) for k in ("full", "long")))
    joins = [*re.findall(r"[^\W\d_]+", str(found.list_patterns["standard"]["end"])), UNTIL.get(found.language, "")]
    return Local(words, {name: months["stand-alone"]["wide"][i] for i, name in enumerate(MONTH_NAMES, 1)},
                 tuple(dict.fromkeys(w for w in said if w.isalpha())), tuple(filter(None, joins)))


def unnamed_days(display: Display) -> bool:
    """Whether the project isn't in English and doesn't name its months itself."""
    return not is_english(display.locale) and not set(MONTH_NAMES) <= set(display.words)


def is_english(locale: str) -> bool:
    return locale[:2].lower() == "en"


def written(at: date | time, form: str, display: Display) -> str:
    """`strftime`, with the names as the project says them."""
    if not isinstance(at, date):
        return at.strftime(form)
    there = local(display.locale)

    def name(match: re.Match[str]) -> str:
        if match[0] in ("%A", "%a"):
            said = display.say((WEEKDAY_NAMES if match[0] == "%A" else SHORT_WEEKDAYS)[at.weekday()])
        else:
            english = (MONTH_NAMES if match[0] == "%B" else SHORT_MONTHS)[at.month - 1]
            alone = match[0] == "%B" and english not in display.words and not _HAS_DAY.search(form)
            said = there.alone[english] if there is not None and alone else display.say(english)
        return said.replace("%", "%%")

    return at.strftime(_NAME.sub(name, form))


class DayNames(NamedTuple):
    """How a project names its days, to find them in a text. Empty for one that writes them in English."""

    months: tuple[tuple[str, int], ...] = ()
    """Each name in small letters, without the dot of a short one, and which month it is, from 1."""
    weekdays: tuple[tuple[str, int], ...] = ()
    links: tuple[str, ...] = ()
    joins: tuple[str, ...] = ()
    month_first: bool = False

    @classmethod
    def of(cls, display: Display) -> DayNames:
        return _names(display.locale, tuple((k, v) for k, v in display.words.items() if k in _NAMES))

    @lru_cache(maxsize=32)  # noqa: B019 - a tuple, and few of them
    def pattern(self, *, one: bool = False) -> str:
        """A day as these names write it: "21. Dezember 2026", "vom 21. bis 22. Dezember", "21 de diciembre de 2026".
        With `one`, a single day beside its weekday, in groups."""
        def group(name: str, inside: str) -> str:
            return f"(?P<{name}>{inside})" if one else f"(?:{inside})"

        month = group("month", _any(k for k, _ in self.months)) + r"\.?"
        weekday = group("weekday", _any(k for k, _ in self.weekdays)) + r"\.?,?\s+"
        links = rf"\s*(?:(?:{_any(self.links)})\s+)?" if self.links else r"\s*"
        number = group("day", r"0?[1-9]|[12]\d|3[01]") + r"(?:\.|er\b|º|ª)?(?!\d)"
        joined = r"\s*(?:[-\u2013\u2014/&,]" + (rf"|(?:{_any(self.joins)})\b" if self.joins else "") + r")\s*"
        days = number if one else rf"{number}(?:{joined}(?:{weekday})?{number}){{0,{MOST_JOINED}}}"
        year = rf"(?:,?{links}" + group("year", r"\d{4}") + r"(?!\d))?"
        whole = rf"{month}\s*{days}{year}" if self.month_first else rf"{days}{links}{month}(?!\w){year}"
        return rf"(?<!\w){weekday}{whole}" if one else rf"(?<!\w)(?:{weekday})?{whole}"


@lru_cache(maxsize=64)
def _names(locale: str, own: tuple[tuple[str, str], ...] = (), *, short: bool = True) -> DayNames:
    there, words = local(locale), dict(own)
    if there is None and not words:
        return DayNames()
    said = {name: name for name in _NAMES} | (there.words if there else {}) | words
    also = [there.words, there.alone] if there else []

    def numbered(*kinds: tuple[str, ...]) -> tuple[tuple[str, int], ...]:
        found = {forms[name].casefold().rstrip("."): number for names in kinds
                 for number, name in enumerate(names, 1) for forms in (*also, said) if forms.get(name)}
        return tuple(sorted(found.items()))

    return DayNames(numbered(*([SHORT_MONTHS] if short else []), MONTH_NAMES), numbered(SHORT_WEEKDAYS, WEEKDAY_NAMES),
                    there.links if there else (), there.joins if there else (),
                    said[DAY].index("{month}") < said[DAY].index("{day}"))


def names_days(texts: Iterable[str], display: Display) -> bool:
    """Whether every text is the name of a month, or every one of a weekday: they have an order without a number."""
    said = {text.casefold().rstrip(".") for text in texts}
    here = DayNames.of(display)
    return any(said <= {*(name.casefold() for name in english), *(name for name, _ in own)} for english, own in (
        ((*MONTH_NAMES, *SHORT_MONTHS), here.months), ((*WEEKDAY_NAMES, *SHORT_WEEKDAYS), here.weekdays)))


@lru_cache(maxsize=1)
def _others() -> DayNames:
    """All other languages as one, to find a day but not to say which it is: a name may be two months' elsewhere."""
    known = [_names(language, short=False) for language in UNTIL]
    return DayNames(tuple(sorted({one for names in known for one in names.months})),
                    tuple(sorted({one for names in known for one in names.weekdays})),
                    tuple(sorted({one for names in known for one in names.links})),
                    tuple(sorted({one for names in known for one in names.joins})))


def any_day(display: Display) -> str:
    """Finds a day in the project's own language or another; empty where only English is known."""
    return "|".join(names.pattern() for names in (DayNames.of(display), _others()) if names.months)


def read_names(display: Display) -> tuple[DayNames, ...]:
    """The names days are read by: the project's own, then those of the other languages. Of these only the full names of
    months: a short one is a word elsewhere ("2 out of 5" is no day in October, as Portuguese would have it)."""
    others = (_names(language, short=False) for language in UNTIL if language != display.locale.lower())
    return tuple(names for names in (DayNames.of(display), *others) if names.months)


def _any(words: Iterable[str]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
