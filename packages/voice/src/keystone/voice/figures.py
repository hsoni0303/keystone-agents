"""Figures as a person says them. An answer shows "$4.2M" and "-3.5%"; a voice says "four point two million US dollars"
and "minus three point five percent", in the language of the answer. Nothing is rounded anew: what is said is what is
shown. Large numbers and those with decimals are written out, because voices often misread "1,234,567" and "4,2". Words
come from Unicode's CLDR, through Babel, and those of numbers from num2words."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from functools import cached_property
from typing import Any

from keystone.core.daynames import MONTH_NAMES, SHORT_MONTHS
from keystone.core.display import CURRENCY_SYMBOLS, Display, number
from keystone.core.errors import require_extra
from keystone.core.units import CURRENCY_SIGNS
from keystone.voice.languages import locale

WORDS = {"en": ("minus", "less than", "to"), "de": ("minus", "weniger als", "bis"), "fr": ("moins", "moins de", "à"),
         "es": ("menos", "menos de", "a"), "it": ("meno", "meno di", "a"), "pt": ("menos", "menos de", "a"),
         "nl": ("min", "minder dan", "tot"), "hi": ("माइनस", "से कम", "से"), "zh": ("负", "少于", "到"),
         "ja": ("マイナス", "未満", "から"), "ko": ("마이너스", "미만", "에서"), "ru": ("минус", "менее", "до")}
"""Minus, less than, to: which CLDR doesn't have."""
AFTER = frozenset({"hi", "ja", "ko"})
"""Languages that say "less than" after the figure."""
OF = {"fr": (" de ", " d’"), "es": (" de ", " de "), "pt": (" de ", " de "), "it": (" di ", " di ")}
"""What stands between a million and what there are a million of."""
POINT = {"en": "point", "de": "Komma", "fr": "virgule", "es": "coma", "it": "virgola", "pt": "vírgula", "nl": "komma"}
"""What stands before decimals that are said one by one."""
UNITS = {"kg": "mass-kilogram", "g": "mass-gram", "mg": "mass-milligram", "t": "mass-tonne", "km": "length-kilometer",
         "m": "length-meter", "cm": "length-centimeter", "mm": "length-millimeter", "l": "volume-liter",
         "L": "volume-liter", "ml": "volume-milliliter", "kWh": "energy-kilowatt-hour",
         "km/h": "speed-kilometer-per-hour", "°C": "temperature-celsius", "°F": "temperature-fahrenheit",
         "h": "duration-hour", "min": "duration-minute", "s": "duration-second", "days": "duration-day",
         "day": "duration-day"}
CLOCK = re.compile(r"\s+(?=\d{1,2}:\d{2})")
SAID_BEFORE = "\0"
DATE_PARTS = {"%d": r"\d{1,2}", "%m": r"\d{1,2}", "%Y": r"\d{4}", "%y": r"\d{2}"}


@dataclass
class Figures:
    """Says the figures of one text: written by the rules of `display`, said in `language`."""

    display: Display = field(default_factory=Display)
    language: str = "en"
    days: set[str] = field(default_factory=set)
    """The days said so far: before a second time of the same day, the day is left out."""

    @cached_property
    def locale(self) -> Any:
        """The language as it is spoken where the figures are from: English with lakh and crore in India."""
        there, spoken = locale(self.display.locale), locale(self.language)
        if spoken.territory or there.language != spoken.language:
            return spoken
        return locale(f"{self.language}_IN") if self.display.grouping == "indian" and not there.territory else there

    @cached_property
    def _say(self) -> Any:
        return require_extra("babel.numbers", "voice")

    @cached_property
    def _marks(self) -> dict[str, str]:
        """The currency of each mark, as this project means it."""
        own = self.display.currency
        return {mark: code for code, mark in CURRENCY_SYMBOLS.items()} | {
            sign: own.meant_by(sign) for sign in CURRENCY_SIGNS} | {own.mark().strip(): own.code}

    @cached_property
    def _scales(self) -> dict[str, Decimal]:
        return {s.suffix.strip(): Decimal(repr(s.scale)) for s in self.display.money_scales}

    @cached_property
    def _between(self) -> str:
        """What stands between thousands: the project's own mark, or a space that keeps a line together, as in what is
        quoted from a page."""
        return re.escape(self.display.thousands_sep) + "\u202f\xa0"

    @cached_property
    def _pattern(self) -> re.Pattern[str]:
        def any_of(names: Any) -> str:
            return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))

        point = re.escape(self.display.decimal_sep)
        grouped = rf"\d{{1,3}}(?:[{self._between}]\d{{2,3}})+|\d+"
        digits = rf"(?:{grouped})(?:{point}\d+)?"
        units = any_of([*(u for u in UNITS if len(u) > 1), "%"]) + "|" + "|".join(  # "the 1980s" are no seconds
            rf"(?<=\s){u}" for u in UNITS if len(u) == 1)
        marks = rf"{any_of(self._marks)}|(?:[A-Z]{{3}}(?=\s?\d))"
        return re.compile(
            rf"(?<![\w.,/:-])(?P<sign>[-−])?(?:(?P<mark>{marks})\s?)?(?P<tiny><|>-)?(?P<low>[-−])?(?P<digits>{digits})"
            rf"(?:\s?(?P<scale>{any_of(self._scales)})(?!\w))?"
            rf"(?:(?P<dash>[-–])(?P<to>{digits}))?(?:\s?(?P<unit>{units})(?!\w))?(?![\w/:]|[.,-]\d)")

    @cached_property
    def _date(self) -> re.Pattern[str]:
        names = "|".join(map(re.escape, self._months))
        parts = DATE_PARTS | {"%b": f"(?:{names})", "%B": f"(?:{names})"}
        own = "".join(parts.get(part, re.escape(part)) for part in re.findall(r"%.|[^%]+", self.display.date_format))
        return re.compile(rf"(?<![\w-])(?:(?P<own>{own})|(?P<iso>\d{{4}}-\d{{2}}-\d{{2}}))(?![\w-])")

    def said(self, text: str) -> str:
        text = re.sub(rf"{SAID_BEFORE}\s+", "", self._date.sub(self._day, text))
        said = self._pattern.sub(self._figure, text)
        return said.replace("\u202f", " ").replace("\xa0", " ")

    def _day(self, found: re.Match[str]) -> str:
        form = "%Y-%m-%d" if found["iso"] else self.display.date_format
        try:
            day = datetime.strptime(self._in_english(found[0]) if found["own"] else found[0], form).date()
        except ValueError:
            return found[0]
        said = str(require_extra("babel.dates", "voice").format_date(day, "long", locale=self.locale))
        if said in self.days and CLOCK.match(found.string, found.end()) is not None:
            return SAID_BEFORE
        self.days.add(said)
        return said

    @cached_property
    def _months(self) -> dict[str, str]:
        """Each month as the project writes it, the longest first, and its English name."""
        said = {self.display.say(name): name for names in (SHORT_MONTHS, MONTH_NAMES) for name in names}
        return dict(sorted(said.items(), key=lambda one: -len(one[0])))

    def _in_english(self, day: str) -> str:
        """A day with the name of its month as `strptime` reads it, short where the project writes it short."""
        for own, name in self._months.items():
            if own in day:
                return day.replace(own, name[:3] if "%b" in self.display.date_format else name)
        return day

    def _value(self, digits: str) -> Decimal:
        return Decimal(re.sub(f"[{self._between}]", "", digits).replace(self.display.decimal_sep, "."))

    def _number(self, digits: str) -> str:
        """The figure for the voice: a bare whole number as it stands (it may be a year or a name)."""
        if digits.isdigit():
            return digits
        decimals = digits.partition(self.display.decimal_sep)[2] if self.display.decimal_sep in digits else ""
        value = self._value(digits)
        if (written := self._written_out(value, decimals)) is not None:
            return written
        form = "#,##0" + ("." + "0" * len(decimals) if decimals else "")
        return str(self._say.format_decimal(value, format=form, locale=self.locale))

    def _written_out(self, value: Decimal, decimals: str = "") -> str | None:
        """A number in words, its decimals one by one; None in a language there are none for."""
        words, point = require_extra("num2words", "voice").num2words, POINT.get(self.locale.language)
        if decimals and point is None:
            return None
        try:
            said = [words(part, lang=str(self.locale)) for part in (int(value), *map(int, decimals))]
        except NotImplementedError:
            return None
        return " ".join([said[0], point, *said[1:]] if point and decimals else said).replace(",", "")

    def _figure(self, found: re.Match[str]) -> str:
        minus, less, to = WORDS.get(self.locale.language, ("−", "<", "–"))
        mark, unit, digits = found["mark"], found["unit"], found["digits"]
        currency = self._marks.get(mark or "", mark)
        if mark and currency not in self._say.list_currencies():
            return found[0]
        if found["dash"] == "-" and not (unit or currency or re.fullmatch(r"(19|20)\d\d", digits)):
            return found[0]  # a number of a phone or a form, not from one to another
        if found["to"]:
            digits_said = f"{self._number(digits)} {to} {self._number(found['to'])}"
        else:
            digits_said = self._number(digits)
        value = self._value(found["to"] or digits)
        if currency:
            said = self._money(digits_said, value, found["scale"], currency)
        elif found["scale"]:
            return found[0]  # "5 M" without a currency may be a size
        else:
            said = self._unit(digits_said, value, unit) if unit else digits_said
        if found["tiny"]:
            said = f"{said} {less}" if self.locale.language in AFTER else f"{less} {said}"
        below = found["sign"] or found["low"] or found["tiny"] == ">-"
        return f"{minus} {said}" if below else said

    def _money(self, digits: str, value: Decimal, scale: str | None, currency: str) -> str:
        between = " "
        if scale:
            value *= self._scales[scale]
            value = Decimal(int(value)) if value == int(value) else value  # the word's form goes by the figures shown
            digits, worded = self._large(value)
            if worded and self.locale.language in OF and value >= 1_000_000:
                plain, elided = OF[self.locale.language]
                name = self._say.get_currency_name(currency, value, locale=self.locale)
                between = elided if name[:1].lower() in "aeiouhé" else plain
        return digits + between + str(self._say.get_currency_name(currency, value, locale=self.locale))

    def _large(self, value: Decimal) -> tuple[str, bool]:
        """A large number with its word ("4.2 million") and all its digits, and whether it has one."""
        if value < 100_000:  # a person says 1,250, not 1.25 thousand
            return self._number(self._shown(value)), False
        exact = value.normalize()
        for decimals in range(len(exact.as_tuple().digits) + 1):
            said = str(self._say.format_compact_decimal(value, format_type="long", locale=self.locale,
                                                        fraction_digits=decimals))
            digits = re.sub(r"[^\d]", "", said).rstrip("0")
            if digits == "".join(map(str, exact.as_tuple().digits)).rstrip("0"):
                shown = re.search(r"\d[\d.,]*\d|\d", said)
                if decimals and shown:
                    whole = self._say.parse_decimal(shown[0], locale=self.locale)
                    said = said.replace(shown[0], self._written_out(whole, shown[0][-decimals:]) or shown[0])
                return said, bool(re.search(r"[^\W\d_]", said))
        return self._number(self._shown(value)), False

    def _shown(self, value: Decimal) -> str:
        """A number as an answer has it."""
        return number(float(value), max(-int(value.normalize().as_tuple().exponent), 0), self.display)

    def _unit(self, digits: str, value: Decimal, unit: str) -> str:
        name = "concentr-percent" if unit == "%" else UNITS[unit]
        try:
            shown = str(require_extra("babel.units", "voice").format_unit(digits, name, "long", locale=self.locale))
            one = str(require_extra("babel.units", "voice").format_unit(value, name, "long", locale=self.locale))
        except ValueError:
            return f"{digits} {unit}"
        # the word's form goes by the number ("1 day"), which Babel can't tell from digits that are written already
        number = str(self._say.format_decimal(value, locale=self.locale))
        return one.replace(number, digits, 1) if number in one else shown
