"""Unit kinds. A unit is written `kind` or `kind:detail`: `money:GBP`, `quantity:kg`, `count`, `percent`, `points`,
`ratio`, `days`, `date`, `datetime`, `clock`, `text`. Percent values are held as percents (12.5 means 12.5%).
`points` are percentage points: the difference between two percents (82% - 71.5% is 10.5 points, not 10.5%). `clock`
is a time of day, held as minutes since midnight."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeGuard

from keystone.core.errors import KeystoneError

KINDS: tuple[str, ...] = (
    "money", "count", "percent", "points", "ratio", "days", "quantity", "date", "datetime", "clock", "text",
    "number")
TIME_KINDS = ("date", "datetime")
CURRENCIES = frozenset((
    "USD", "EUR", "GBP", "INR", "JPY", "CNY", "AUD", "CAD", "NZD", "CHF", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF",
    "RON", "TRY", "ILS", "AED", "SAR", "QAR", "EGP", "ZAR", "NGN", "KES", "BRL", "MXN", "ARS", "CLP", "COP", "SGD",
    "HKD", "TWD", "KRW", "THB", "IDR", "MYR", "PHP", "VND", "PKR", "BDT", "LKR", "UAH", "RUB"))
"""The codes known in what is read. Not every one there is: many are also words ("ALL", "TOP")."""
CURRENCY_SIGNS: dict[str, tuple[str, ...]] = {
    "$": ("USD", "AUD", "CAD", "NZD", "SGD", "HKD", "TWD", "MXN", "ARS", "CLP", "COP"), "€": ("EUR",),
    "£": ("GBP",), "¥": ("JPY", "CNY"), "₹": ("INR",), "₩": ("KRW",), "₺": ("TRY",), "₪": ("ILS",),
    "₱": ("PHP",), "₫": ("VND",), "฿": ("THB",), "₦": ("NGN",), "₴": ("UAH",), "₽": ("RUB",)}
"""The currencies written with each sign. A sign that stands alone is the project's own currency where that is one of
them, and else the first (`Currency.meant_by`)."""
CURRENCY_NAMES: dict[str, tuple[str, ...]] = {
    "dollar": CURRENCY_SIGNS["$"], "euro": ("EUR",), "pound": ("GBP", "EGP"), "rupee": ("INR", "PKR", "LKR"),
    "Rs": ("INR", "PKR", "LKR"),
    "yen": ("JPY",), "yuan": ("CNY",)}


def is_number(value: object) -> TypeGuard[int | float]:
    """Whether a value is a figure: Python counts True and False as numbers too."""
    return isinstance(value, int | float) and not isinstance(value, bool)


def split(unit: str | None) -> tuple[str, str | None]:
    """`money:GBP` -> ("money", "GBP"); None -> ("number", None). Days are one unit, also written as a quantity."""
    if not unit:
        return "number", None
    kind, _, detail = unit.partition(":")
    if kind == "quantity" and detail in ("day", "days"):
        return "days", None
    return kind, detail or None


ALIASES = {"%": "percent", "pct": "percent", "per cent": "percent", "day": "days", "number": "number",
           "pp": "points", "pts": "points", "percentage points": "points",
           **dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), "quantity:h"),
           **dict.fromkeys(("min", "mins", "minute", "minutes"), "quantity:min"),
           **{sign: f"money:{codes[0]}" if len(codes) == 1 else "money"
              for sign, codes in CURRENCY_SIGNS.items()}}
"""What people write for a unit. A sign that several currencies share says only that it is money: what it was worked out
from says which, or the project's own currency."""


def currencies(written: str) -> tuple[str, ...]:
    """The currencies that a sign, a name or a code may stand for."""
    return CURRENCY_SIGNS.get(written) or CURRENCY_NAMES.get(written) or (written,)


def normalize_unit(text: str) -> str | None:
    """A unit as keystone writes it, from what a model may type: `percent`, `%`, `USD` (a currency code), `days`,
    `money:EUR`. None when it is not a unit."""
    cleaned = text.strip()
    if is_known(cleaned):
        return cleaned
    if cleaned.lower() in ALIASES:
        return ALIASES[cleaned.lower()]
    if len(cleaned) == 3 and cleaned.isalpha() and cleaned.isupper():
        return f"money:{cleaned}"
    return None


def kind_of(unit: str | None) -> str:
    return split(unit)[0]


AMOUNTS = {"money": ("count", "days", "quantity"), "quantity": ("count", "days"), "days": ("count",)}
"""An amount for each of something is still that amount: pounds a loan, a kilo or a day are pounds."""


def is_known(unit: str | None) -> bool:
    return kind_of(unit) in KINDS


def addable(a: str | None, b: str | None) -> bool:
    """Whether figures in these units can be summed: same kind and detail; never percents, ratios, dates or text."""
    ka, da = split(a)
    kb, db = split(b)
    if ka != kb or ka in ("percent", "ratio", *TIME_KINDS, "clock", "text"):
        return False
    return da == db or da is None or db is None


def comparable(a: str | None, b: str | None) -> bool:
    """Whether two figures can be compared (higher, lower, same)."""
    ka, da = split(a)
    kb, db = split(b)
    if "text" in (ka, kb):
        return False
    if "number" in (ka, kb):
        return True
    return ka == kb and (da == db or da is None or db is None)


def result_unit(a: str | None, b: str | None, op: str) -> str | None:
    """The unit of `a op b` when code does the arithmetic; None for a plain number."""
    ka, _ = split(a)
    kb, _ = split(b)
    if op in ("+", "-"):
        if ka == kb == "percent":
            return "points" if op == "-" else a
        if {ka, kb} == {"percent", "points"}:
            return "percent"
        return a or b
    if op == "*":
        if ka in ("number", "ratio") or (kb in AMOUNTS and ka in AMOUNTS[kb]):  # a price times how many
            return b
        return a if kb in ("number", "ratio") or (ka in AMOUNTS and kb in AMOUNTS[ka]) else None
    if op == "/":
        if a is not None and split(a) == split(b):
            return "ratio"
        return a if kb in ("number", "ratio") or (ka in AMOUNTS and kb in AMOUNTS[ka]) else None
    return None


def given_unit(unit: str | None, used: Iterable[str | None]) -> str | None:
    """The unit a model gives to what it worked out from figures in these units. Money stays in a currency it was
    worked out from: `money` alone means that one, and another is refused."""
    kind, code = split(unit)
    codes = {detail for one in used if (of := split(one))[0] == "money" and (detail := of[1])}
    if kind != "money" or not codes or code in codes:
        return unit
    if code is None:
        return f"money:{codes.pop()}" if len(codes) == 1 else unit
    raise KeystoneError(f"this is worked out from money in {' and '.join(sorted(codes))}, so it isn't in {code}",
                        fix=f"leave `unit` out; to convert, first hold the rate with the unit {code}, then multiply")


_MEASURES: dict[str, tuple[str, float]] = {
    **dict.fromkeys(("w", "watt", "watts"), ("W", 1.0)),
    **dict.fromkeys(("kw", "kilowatt", "kilowatts"), ("W", 1000.0)),
    "wh": ("Wh", 1.0), "kwh": ("Wh", 1e3), "mwh": ("Wh", 1e6),
    **dict.fromkeys(("g", "gram", "grams"), ("g", 1.0)),
    **dict.fromkeys(("kg", "kilo", "kilos", "kilogram", "kilograms"), ("g", 1000.0)),
    **dict.fromkeys(("t", "tonne", "tonnes"), ("g", 1000000.0)),
    **dict.fromkeys(("m", "metre", "metres", "meter", "meters"), ("m", 1.0)), "cm": ("m", 0.01), "mm": ("m", 0.001),
    **dict.fromkeys(("km", "kilometre", "kilometres", "kilometer", "kilometers"), ("m", 1000.0)),
    **dict.fromkeys(("l", "litre", "litres", "liter", "liters"), ("l", 1.0)), "ml": ("l", 0.001),
    **dict.fromkeys(("min", "mins", "minute", "minutes"), ("min", 1.0)),
    **dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), ("min", 60.0)),
}


def measure(word: str | None) -> tuple[str, float] | None:
    """What a unit of measure measures and how many of the plain one it is: "kW" is 1,000 W. None for any other word."""
    kind, detail = split(word)
    return _MEASURES.get((detail or kind).lower())
