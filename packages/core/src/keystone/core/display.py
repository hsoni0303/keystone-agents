"""How figures are shown: code renders every number (the model never formats one). Rules come from a pack's
`display.yaml`; the defaults suit English text in US dollars."""

from __future__ import annotations

import math
import re
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator

from keystone.core import units
from keystone.core.daynames import local, written
from keystone.core.strict import Strict
from keystone.core.words import phrase, unfit

NOT_CHECKED = phrase("Not fully checked")
YES, NO = phrase("yes"), phrase("no")
AS_OF, COVERS = phrase("Data as of {}."), phrase("Figures cover: {}.")
"""What stands under an answer, for the eyes."""
"""How the line begins that says so under an answer."""
DAYS, POINTS = (phrase("{} day"), phrase("{} days")), (phrase("{} point"), phrase("{} points"))
"""One of them, and any other number."""
CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "₹", "JPY": "¥", "CNY": "¥", "AUD": "A$", "CAD": "C$"}


class Currency(Strict):

    code: str = "USD"
    symbol: str | None = None

    def mark(self) -> str:
        return self.symbol or CURRENCY_SYMBOLS.get(self.code, self.code + " ")

    def uses(self, written: str) -> bool:
        """Whether a sign or a name stands for this currency where no other is named."""
        return self.code in units.currencies(written) or written == self.symbol

    def meant_by(self, sign: str) -> str:
        """The currency a sign stands for in this project: its own where that is written so, else the one most people
        mean by it."""
        return self.code if self.uses(sign) else units.currencies(sign)[0]

    def settled(self, unit: str) -> str:
        """A unit as it is held: `money:$`, as a file is read, with the currency it means here."""
        kind, detail = units.split(unit)
        return f"money:{self.meant_by(detail)}" if kind == "money" and detail in units.CURRENCY_SIGNS else unit


class Scale(Strict):
    """A money scale: `{name: million, scale: 1e6, suffix: M}`."""

    name: str
    scale: float
    suffix: str


STANDARD_SCALES = [Scale(name="thousand", scale=1e3, suffix="k"), Scale(name="million", scale=1e6, suffix="M"),
                   Scale(name="billion", scale=1e9, suffix="B")]


class Display(Strict):
    """Display rules. `money_scale: auto` picks the largest scale the value reaches, from `auto_scale_from` up
    (smaller amounts show whole); `none` always shows it whole; a scale's name always uses that scale."""

    locale: str = "en"
    decimal_sep: str = "."
    thousands_sep: str = ","
    grouping: Literal["standard", "indian"] = "standard"
    currency: Currency = Field(default_factory=Currency)
    money_scales: list[Scale] = Field(default_factory=lambda: list(STANDARD_SCALES))
    money_scale: str = "auto"
    auto_scale_from: float = 1e6
    significant: int = 3
    decimals: dict[str, int] = Field(default_factory=lambda: {
        "money": 2, "percent": 1, "points": 1, "ratio": 2, "quantity": 2, "days": 1, "count": 0, "number": 2})
    date_format: str = "%d %b %Y"
    datetime_format: str = "%d %b %Y %H:%M %Z"
    month_format: str = "%b %Y"
    time_format: str = "%H:%M"
    timezone: str = "UTC"
    null: str = "—"
    quantity_words: dict[str, str] = Field(default_factory=dict)
    words: dict[str, str] = Field(default_factory=dict, description=(
        "what keystone says to people in its own words, said your way: {'Next steps': 'Nächste Schritte'} "
        "(`keystone words` lists them all)"))

    @field_validator("words")
    @classmethod
    def _same_places(cls, words: dict[str, str]) -> dict[str, str]:
        if wrong := unfit(words):
            raise ValueError(f"these must fill in the same as the English text: {'; '.join(wrong)}")
        return words

    def mark(self, code: str | None = None) -> str:
        """What stands before an amount of money: the project's own mark, or that of another currency."""
        return self.currency.mark() if code in (None, self.currency.code) else Currency(code=code).mark()

    def say(self, phrase: str, *values: object, **named: object) -> str:
        """A phrase of `keystone.core.words` as this project says it, with what is filled in."""
        said = self.words.get(phrase)
        if said is None:  # months and weekdays have names in every language
            said = there.words.get(phrase, phrase) if (there := local(self.locale)) else phrase
        return said.format(*values, **named) if values or named else said


DEFAULT_DISPLAY = Display()
MINUTES_A_DAY = 24 * 60


def _group(digits: str, display: Display) -> str:
    sep = display.thousands_sep
    if len(digits) <= 3 or not sep:
        return digits
    if display.grouping == "indian":
        head, tail = digits[:-3], digits[-3:]
        parts: list[str] = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        return sep.join([*parts, tail])
    out: list[str] = []
    while digits:
        out.insert(0, digits[-3:])
        digits = digits[:-3]
    return sep.join(out)


def as_number(text: str, display: Display = DEFAULT_DISPLAY) -> float | None:
    """A number that somebody wrote, as this project writes them ("1.234,50" where a comma parts the decimals) or else
    as machines do ("1234.5"). None for what is neither: "12,50" is no number where a comma parts thousands."""
    sep = r"\s" if display.thousands_sep.isspace() else re.escape(display.thousands_sep)
    grouped = rf"|\d{{1,3}}(?:{sep}\d{{2,3}})*{sep}\d{{3}}" if sep else ""
    found = re.fullmatch(rf"([+-]?(?:\d+{grouped}))(?:{re.escape(display.decimal_sep)}(\d+))?", text.strip())
    try:
        value = float(f"{re.sub(r'[^0-9+-]', '', found[1])}.{found[2] or 0}" if found else text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def rounded(value: float, decimals: int) -> str:
    """Halves go up, as people round them. In the machine 9.25 may be a little less: only 15 digits are sure."""
    exact = Decimal(f"{value:.15g}" if abs(value) < 1e15 else value)
    with localcontext(rounding=ROUND_HALF_UP):
        return f"{exact:.{decimals}f}"


def number(value: float, decimals: int, display: Display = DEFAULT_DISPLAY, *, fixed: bool = False) -> str:
    """A number with grouping and at most `decimals` decimals; trailing zeros removed unless `fixed` (then a
    fraction keeps all its decimals: 12.50, while 12 stays 12)."""
    if math.isnan(value) or math.isinf(value):
        return display.null
    negative = value < 0
    text = rounded(abs(value), max(decimals, 0))
    whole, _, frac = text.partition(".")
    if not (fixed and frac.strip("0")):
        frac = frac.rstrip("0")
    shown = _group(whole, display) + (display.decimal_sep + frac if frac else "")
    return ("-" if negative and shown.strip("0.,") else "") + shown


def _significant_decimals(value: float, significant: int, cap: int) -> int:
    if value == 0:
        return 0
    digits_before = math.floor(math.log10(abs(value))) + 1
    return max(0, min(cap, significant - digits_before))


def _tiny(value: float, decimals: int, display: Display) -> str | None:
    """A non-zero value too small to show at this precision keeps its first digit, up to two places further on, and is
    shown as a bound beyond them, never as 0."""
    if value == 0 or abs(value) >= 10 ** -decimals:
        return None
    for more in (1, 2):
        if abs(value) >= 10 ** -(decimals + more):
            return number(value, decimals + more, display)
    decimals += 2
    return ("<" if value > 0 else ">-") + number(10 ** -decimals, decimals, display)


def money(value: float, currency: str | None, display: Display, significant: int | None) -> str:
    mark = display.mark(currency)
    scale = None
    if display.money_scale == "auto":
        scale = next((s for s in sorted(display.money_scales, key=lambda s: -s.scale)
                      if abs(value) >= max(s.scale, display.auto_scale_from)), None)
    elif display.money_scale != "none":
        scale = next((s for s in display.money_scales if s.name == display.money_scale), None)
    shown_value = value / scale.scale if scale else value
    decimals = display.decimals.get("money", 2)
    if significant is not None and scale:
        decimals = _significant_decimals(shown_value, significant, decimals)
    if (tiny := _tiny(shown_value, decimals, display)) is not None:
        return mark + tiny
    sign = "-" if shown_value < 0 else ""
    digits = number(abs(shown_value), decimals, display, fixed=scale is None)
    return f"{sign}{mark}{digits}{scale.suffix if scale else ''}"


def as_moment(value: Any) -> datetime | date | None:
    if isinstance(value, datetime | date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value) if len(value) == len("2026-12-24") else datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def moment(value: Any, kind: str, display: Display) -> str:
    found = as_moment(value)
    if found is None:
        return str(value)
    if kind == "date" or not isinstance(found, datetime):
        return written(found, display.date_format, display)
    if found.tzinfo is not None:
        found = found.astimezone(ZoneInfo(display.timezone))
    return written(found, display.datetime_format, display).strip()


def figure(value: Any, unit: str | None = None, display: Display = DEFAULT_DISPLAY,
           significant: int | None = None) -> str:
    """One figure as the reader sees it."""
    kind, detail = units.split(unit)
    if value is None:
        return display.null
    if kind in units.TIME_KINDS:
        return moment(value, kind, display)
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return display.say(YES if value else NO) if isinstance(value, bool) else str(value)
    value = float(value)
    if kind == "clock":
        return time(*divmod(int(value) % MINUTES_A_DAY, 60)).strftime(display.time_format)
    if kind == "money":
        return money(value, detail, display, significant)
    decimals = display.decimals.get(kind, display.decimals.get("number", 2))
    if kind == "count" and not value.is_integer():  # an average of counts: 1.5 orders a day are not 2
        decimals = max(decimals, display.decimals.get("number", 2))
    if significant is not None and kind in ("number", "quantity", "ratio"):
        decimals = _significant_decimals(value, significant, decimals) if abs(value) < 10 ** significant else 0
    tiny = _tiny(value, decimals, display)
    text = tiny if tiny is not None else number(value, decimals, display)
    if kind == "percent":
        return text + "%"
    if kind == "points":
        return display.say(POINTS[abs(value) != 1], text)
    if kind == "days":
        return display.say(DAYS[abs(value) != 1], text)
    if kind == "quantity" and detail:
        return f"{text} {display.quantity_words.get(detail, detail)}"
    return text
