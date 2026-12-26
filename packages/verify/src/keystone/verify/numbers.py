"""The numbers a text writes: where each stands, its value, and the unit it is written with ("€20", "20 days", "42%",
"three"). Dates, list ordinals, quoted names, what a rate is counted over and a pack's constants are no figures."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Literal

from text_to_num import Token, find_numbers

from keystone.core.daynames import MOST_JOINED, any_day
from keystone.core.digits import Digits, Writing, digits_pattern, read_digits
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.pack import FigureRules
from keystone.core.references import BRACED
from keystone.core.units import CURRENCIES, CURRENCY_NAMES, CURRENCY_SIGNS, currencies
from keystone.verify.multiples import MULTIPLES

CURRENCY = "".join(CURRENCY_SIGNS)
CURRENCY_CODES = "|".join(sorted(CURRENCIES))
SIGN_AFTER = rf"([{CURRENCY}])(?!\s?[\d{{])"
"""The sign of the amount before it, and not of one that follows."""
_CURRENCY_WORDS = "|".join(CURRENCY_NAMES)
SCALES = {"k": 1e3, "K": 1e3, "thousand": 1e3, "M": 1e6, "million": 1e6, "mn": 1e6, "B": 1e9, "bn": 1e9,
          "billion": 1e9, "L": 1e5, "lakh": 1e5, "lakhs": 1e5, "Cr": 1e7, "cr": 1e7, "crore": 1e7, "crores": 1e7}
DASH = r"\-\u2010\u2011\u2012\u2013\u2014\u2212"
"""Every dash a writer types, for use inside a pattern's brackets."""
_SCALE = re.compile(rf"\s?({'|'.join(sorted(SCALES, key=len, reverse=True))})\b")
_UNITS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("percent", re.compile(r"\s?%|\s?(?:percent|per cent|pct|percentage points?|points?|pts?|pp)\b", re.IGNORECASE)),
    ("days", re.compile(rf"[\s{DASH}]?days?\b", re.IGNORECASE)),
    ("money", re.compile(rf"\s?(?:{SIGN_AFTER}|(?:(?P<code>{CURRENCY_CODES})|(?P<name>{_CURRENCY_WORDS})s?)\b)")))
_CODE_BEFORE = re.compile(rf"\b(?P<code>{CURRENCY_CODES}|Rs)\.?\s?$")
LONGEST_CODE = max(map(len, CURRENCIES)) + 2
"""With the dot and the space after it: how far before a number its currency is looked for."""
_MONTH = r"(?:(?:jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b\.?|(?-i:May|MAY)\b|" \
         r"(?:january|february|march|april|june|july|august|september|october|november|december)\b)"
_WEEKDAY = r"(?:(?:mon|tues?|wed|thur?s?|fri|sat|sun|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b\.?,?\s+)"
_DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\b"
_JOINED = rf"\s*(?:[{DASH}/&]|,?\s*(?:and|to|or|until|till|through)\b)\s*"
_DAYS = rf"{_DAY}(?:(?:,\s*{_DAY}){{0,{MOST_JOINED}}}{_JOINED}{_WEEKDAY}?{_DAY}){{0,{MOST_JOINED}}}"
_YEAR = r"(?:,?\s+\d{4}\b)"
_NAMED = ("week|part|step|page|section|row|line|option|question|phase|chapter|version|table|appendix|band|tier|stage|"
          "scenario|rule|item")
DATES = re.compile(
    rf"\b\d{{4}}([{DASH}/.])\d{{1,2}}\1\d{{1,2}}\b|\b(?:19|20)\d\d[{DASH}](?:0[1-9]|1[0-2])\b(?![.,]\d)"
    rf"|\b\d{{1,2}}([{DASH}/.])\d{{1,2}}\2(?:\d{{4}}|\d{{2}})\b"
    rf"|\b{_WEEKDAY}?{_DAYS}\s+(?:of\s+)?{_MONTH}{_YEAR}?"
    rf"|\b{_MONTH}\s+{_DAYS}(?!,\d){_YEAR}?"
    rf"|\b{_WEEKDAY}{_DAY}(?:{_JOINED}{_WEEKDAY}{_DAY})+"
    r"|\b\d{1,2}:\d{2}\b", re.IGNORECASE)
"""A day, or several that share a month ("Mon 21 to Tue 22 December", "Dec 21-22, 2026"), and a time of day."""
NAMED = re.compile(rf"\b(?:(?:{_NAMED})s?\s+\d{{1,3}}\b(?:{_JOINED}\d{{1,3}}\b)*|levels?\s+1?\d\b(?:{_JOINED}1?\d\b)*)"
                   r"(?![.,]\d|\s?%)", re.IGNORECASE)
"""A number that names its thing: "week 52", "rows 1-5". A level of 95 is measured."""
RATE_BASE = re.compile(r"\b(?:per|(?:for|in|out of|of) every)[\s-]+(?:a\s+)?"
                       r"(?:1[0,]*0|ten|hundred|thousand|million)\b(?![.,]\d|\s?%)", re.IGNORECASE)
"""What a rate is counted over: "per 1,000 loans"."""
ORDINAL = re.compile(r"^\s*\d{1,2}[.)]\s", re.MULTILINE)
QUOTED = re.compile(r"\"[^\"\n]{1,80}\"|“[^”\n]{1,80}”|(?<!\w)'[^'\n]{1,60}'(?!\w)")
"""An apostrophe opens no quote: "North's 40 beat South's 30"."""
_COUNTED = re.compile(r"\b(?:were|are|had|has|have|sold|made|got|only|around|nearly|almost|some|exactly|roughly|"
                      r"approximately|least|another|counted|received|shipped|total(?:led|ed)?)\s+$", re.IGNORECASE)
_THINGS = re.compile(r"\s+[a-z]{3,}")
"""Between the two, a number like a year is one of things: "there were 1950 orders", but not "the 1950 orders"."""
_POWER = re.compile(r"[eE][+-]?(\d{1,2})\b")
"""How a program writes a large number: "1e6"."""
_GLUED = re.compile(r"(?:mins?|hrs?|h|kg|KG|g|km|cm|mm|ml|bps|[^\W\d_]{4,})\b")
"""What is written right on a number and leaves it one: "45min", "300orders". "3rd", "4G" and "2nd" are none."""
_MONEY_SCALE = re.compile(r"(m|b)\b")
"""After a currency's sign a small letter is a scale too: "$5m"."""
_WORD = re.compile(r"[^\W\d_]+")
_JOINED_ON = re.compile(rf"[{DASH}][^\W\d_]")
"""A number joined to a word states nothing ("two-wheeler"), unless that word is a unit."""
_DOZEN = re.compile(r"\bdozens?\b", re.IGNORECASE)
"""States a figure, and no parser of numbers reads it as one."""
OH = re.compile(r"^o$", re.IGNORECASE)
"""Said for nought in a phone number; in "nine o'clock" it is none."""
_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
_TIME_WORDS = ((re.compile(r"\b(?:noon|midday)\b", re.IGNORECASE), 12.0),
               (re.compile(r"\bhalf past\b", re.IGNORECASE), 30.0),
               (re.compile(r"\bquarter (?:past|to)\b", re.IGNORECASE), 15.0))
_RANGE = re.compile(rf"\s?(?:[{DASH}]|to)\s?")

Kind = Literal["money", "percent", "days", "quantity", "scaled"]


@dataclass(frozen=True)
class TypedFigure:
    """A number as written, with the unit written beside it. `kind` is None for a bare one, `scaled` for one that says
    only its size ("4.2M"); `value` None for words that state a figure without one ("half", "three times the")."""

    text: str
    start: int
    end: int
    value: float | None
    kind: Kind | None = None
    detail: str | None = None
    """The measure of a quantity, or what names the currency of money: a sign, a code or a word."""
    step: float = 1.0
    """What its last digit stands for: 10,000 in 4.27M."""

    def in_unit_of(self, other: TypedFigure) -> bool:
        """Whether both may be in one unit: "$5", "5 dollars" and "5 USD" may."""
        if self.kind == other.kind == "money" and self.detail and other.detail:
            return not set(currencies(self.detail)).isdisjoint(currencies(other.detail))
        return (self.kind, self.detail) == (other.kind, other.detail)


@lru_cache(maxsize=8)
def _number(writing: Writing) -> re.Pattern[str]:
    return re.compile(rf"(?<![^\W_])(?:(?<![./])|(?<=\bRs\.))(?<![^\W_]_)(?<!\d[,:])(?<!//)(?<![A-Za-z][{DASH}])"
                      rf"(?P<cur>[{CURRENCY}])?\s?"
                      rf"(?P<num>{digits_pattern(writing)})(?![\d:]|/\d|[.,]\d)")


def _in_digits(text: str, writing: Writing) -> Iterator[tuple[re.Match[str], Digits]]:
    for m in _number(writing).finditer(text):
        yield from ((m, one) for one in read_digits(text, *m.span("num"), writing))


def count_numbers(text: str, display: Display) -> int:
    """How many numbers a text writes in digits."""
    return sum(1 for _ in _in_digits(text, Writing.of(display)))


def days_pattern(display: Display) -> re.Pattern[str]:
    """`DATES`, and days as the project and other languages name them."""
    return _with_english(any_day(display))


@lru_cache(maxsize=8)
def _with_english(others: str) -> re.Pattern[str]:
    return re.compile(f"{others}|{DATES.pattern}", re.IGNORECASE) if others else DATES


def mask(text: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def quantity_word(text: str, at: int, quantities: Collection[str]) -> tuple[str, int] | None:
    """The unit of measure written at a place in the text ("12 km", "12 visits" for `visit`) and where it ends."""
    for name in sorted(quantities, key=len, reverse=True):
        found = re.compile(rf"[\s{DASH}]?{re.escape(name)}(?:(?<=\w\w)s)?(?!\w)",
                           0 if len(name) == 1 else re.IGNORECASE).match(text, at)
        if found:
            return name, found.end()
    return None


def _unit_after(text: str, at: int, quantities: Collection[str]) -> tuple[Kind | None, str | None, float, int]:
    """The unit and the scale written after a number, and where they end."""
    if (quantity := quantity_word(text, at, quantities)) is not None:
        return "quantity", quantity[0], 1.0, quantity[1]
    scale, end = 1.0, at
    if (scaled := _SCALE.match(text, at)) is not None:
        scale, end = SCALES[scaled.group(1)], scaled.end()
        if len(scaled.group(1)) > 2 and (twice := _SCALE.match(text, end)) is not None and len(twice.group(1)) > 2:
            scale, end = scale * SCALES[twice.group(1)], twice.end()  # 8 lakh crore
        if (quantity := quantity_word(text, end, quantities)) is not None:
            return "quantity", quantity[0], scale, quantity[1]
    for kind, words in _UNITS:
        if (found := words.match(text, end)) is not None:
            return kind, next(filter(None, found.groups())) if kind == "money" else None, scale, found.end()  # type: ignore[return-value]
    return "scaled" if scale != 1.0 else None, None, scale, end


def _digits(text: str, quantities: Collection[str], writing: Writing) -> list[TypedFigure]:
    found: list[TypedFigure] = []
    for m, one in _in_digits(text, writing):
        power = _POWER.match(text, one.end)
        kind, detail, scale, end = _unit_after(text, power.end() if power else one.end, quantities)
        if power is not None:
            kind, scale = kind or "scaled", scale * float(f"1{power.group(0)}")
        if m["cur"] and kind is None and scale == 1.0 and (small := _MONEY_SCALE.match(text, end)) is not None:
            scale, end = SCALES[small[1].upper()], small.end()
        if end == one.end and re.compile(r"_*[^\W_]").match(text, end) and _GLUED.match(text, end) is None:
            continue  # part of a word: 3rd, 4G
        start = one.start
        if m["cur"]:
            kind, detail = "money", m["cur"]
            start = m.start("cur") if start == m.start("num") else start
        elif (code := _CODE_BEFORE.search(text, max(0, start - LONGEST_CODE), start)) is not None:
            kind, detail, start = "money", code["code"], code.start()
        value = float(one.raw)
        if kind is None and re.fullmatch(r"\d{4}", text[one.start:one.end]) and 1900 <= value <= 2100 \
                and not (_COUNTED.search(text, max(0, start - 20), start) and _THINGS.match(text, end)):
            continue
        found.append(TypedFigure(text[start:end], start, end, value * scale, kind, detail,
                                 scale * float(10.0 ** -len(one.raw.partition(".")[2]))))
    for i in range(len(found) - 2, -1, -1):  # a range's start is in its end's unit
        first, last = found[i], found[i + 1]
        if first.kind is None and _RANGE.fullmatch(text[first.end:last.start]):
            found[i] = replace(first, kind=last.kind, detail=last.detail)
    return found


def in_digits(text: str, quantities: frozenset[str], display: Display) -> tuple[TypedFigure, ...]:
    """The numbers a source writes in digits, each with the unit beside it."""
    return _source_digits(text, quantities, Writing.of(display))


@lru_cache(maxsize=256)
def _source_digits(text: str, quantities: frozenset[str], writing: Writing) -> tuple[TypedFigure, ...]:
    return tuple(_digits(text, quantities, writing))


class _Word(Token):  # type: ignore[misc]
    def __init__(self, word: str) -> None:
        self.word = word

    def text(self) -> str:
        return self.word


@lru_cache(maxsize=512)
def _spelled(text: str, language: str) -> tuple[tuple[int, int, float], ...]:
    """The numbers said in words. A single "one" is a pronoun, and an ordinal is a place."""
    words = list(_WORD.finditer(text))
    try:
        said = find_numbers([_Word(OH.sub("-", w.group(0))) for w in words], language, 2.0) if words else []
    except ValueError:  # a language the parser doesn't know
        return ()
    return tuple((words[n.start].start(), words[n.end - 1].end(), float(n.value)) for n in said if not n.is_ordinal)


def _stated(text: str, language: str) -> list[tuple[int, int, float]]:
    return [one for one in _spelled(text, language)
            if not _JOINED_ON.match(text, one[1]) or _UNITS[1][1].match(text, one[1])]


def typed_figures(text: str, rules: FigureRules | None = None, *, quantities: Collection[str] = (),
                  display: Display = DEFAULT_DISPLAY, names: Collection[tuple[int, int]] = ()) -> list[TypedFigure]:
    """The figures typed in `text`, outside references. `quantities` are the units of measure in use, `names` the
    places where the text writes a name the data holds ("0-30 days", "Lake 7")."""
    rules, writing = rules or FigureRules(), Writing.of(display)
    masked = mask(text, BRACED)
    for a, b in names:
        masked = masked[:a] + " " * (b - a) + masked[b:]
    for pattern in (days_pattern(display), NAMED, RATE_BASE, ORDINAL, QUOTED):
        masked = mask(masked, pattern)
    for constant in rules.constants:
        # a whole token only: "24" must not hide the 24 inside 1,240, 24.5, 24% or $24
        token = rf"(?<![\w.,{CURRENCY}]){re.escape(constant)}(?!\w|[.,]\d|\s?%)"
        masked = mask(masked, re.compile(token, re.IGNORECASE))
    multiples = [TypedFigure(m.group(0), m.start(), m.end(), None) for m in MULTIPLES.finditer(masked)]
    masked = mask(masked, MULTIPLES)
    found = [*multiples, *_digits(masked, quantities, writing)]
    for start, end, value in _stated(masked, writing.language):
        if any(f.start < end and start < f.end for f in found):  # the scale of digits: "5 thousand"
            continue
        kind, detail, scale, stop = _unit_after(masked, end, quantities)
        found.append(TypedFigure(text[start:stop], start, stop, value * scale, kind, detail))
    also = [re.compile(rf"\b{re.escape(word)}\b", re.IGNORECASE) for word in rules.spelled_also]
    for words in (_DOZEN, *also):
        found += [TypedFigure(m.group(0), m.start(), m.end(), None) for m in words.finditer(masked)
                  if not any(f.start < m.end() and m.start() < f.end for f in found)]
    return sorted(found, key=lambda f: f.start)


def given_numbers(text: str, display: Display = DEFAULT_DISPLAY) -> set[float]:
    """The numbers somebody who writes `text` has given, for others to use: those of a "fifteen-minute" break too."""
    return written_numbers(text, display) | {value for language in _languages(display)
                                             for _, _, value in _spelled(text, language)}


def is_time(text: str) -> bool:
    """Whether it is a time of day and nothing else."""
    return _TIME.fullmatch(text.strip()) is not None


def written_numbers(text: str, display: Display = DEFAULT_DISPLAY) -> set[float]:
    """Every number `text` states: as its digits say, with the scale written after it ("1.2M" is 1.2 and 1,200,000), and
    the hours and minutes of a time of day."""
    found: set[float] = set()
    for _, one in _in_digits(text, Writing.of(display)):
        value = float(one.raw)
        found |= {value, value * _unit_after(text, one.end, ())[2]}
        if (power := _POWER.match(text, one.end)) is not None:
            found.add(value * float(f"1{power.group(0)}"))
    found |= {float(part) for time in _TIME.findall(text) for part in time}
    found |= {minutes for words, minutes in _TIME_WORDS if words.search(text)}
    return found | {value for language in _languages(display) for _, _, value in _stated(text, language)}


def _languages(display: Display) -> set[str]:
    """People and pages write English beside the project's own language."""
    return {"en", Writing.of(display).language}
