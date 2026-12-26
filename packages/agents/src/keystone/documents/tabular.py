"""Tables as people write them (on a web page, in a file) turned into rows with plain column names, and numbers as
numbers."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from keystone.core.units import CURRENCIES, CURRENCY_SIGNS, currencies, is_number

MEASURES = frozenset((
    "kg", "g", "mg", "t", "lb", "oz", "km", "m", "cm", "mm", "mi", "ft", "l", "ml", "h", "hours", "min", "minutes",
    "kWh", "km/h", "m²", "km²", "°C", "°F"))
ENDINGS = {m.lower(): m for m in MEASURES if len(m) > 1 and m != "min"} | {  # `price_min` is the lowest price
    "kmh": "km/h", "pct": "%", "percent": "%", "days": "days"} | {
    c.lower(): c for c in ("EUR", "USD", "GBP", "INR", "CHF", "JPY")}
"""What the end of a column's name says of its unit: `rain_mm`, `price_eur`."""
_SIGNS = "".join(CURRENCY_SIGNS)
CELL = re.compile(rf"(?P<sign>-?)(?P<before>[{_SIGNS}]?)\s?(?P<number>(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?)\s?"
                  rf"(?P<after>[%{_SIGNS}]?)")
IN_BRACKETS = re.compile(r"[(\[]([^()\[\]]+)[)\]]\s*$")
AT_THE_END = re.compile(r"[a-zA-Z0-9]_([a-zA-Z]{2,})\s*$")
CODE = re.compile(r"0\d")
"""A number that starts with a nought ("0101") names something: as 101 it would name something else."""
YEAR = re.compile(r"(?:1[5-9]|20)\d\d")
MAX_COLUMNS = 40


class AsWritten(str):
    """A cell that is not to be read as a number."""

    __slots__ = ()


def column_names(header: Sequence[Any], width: int) -> list[str]:
    """Plain, unique column names: they become part of references, so only letters, digits and underscores."""
    names = [re.sub(r"\W+", "_", str(h)).strip("_").lower()[:40] or f"column_{i + 1}"
             for i, h in enumerate([*header, *[""] * (width - len(header))][:width])]
    seen: Counter[str] = Counter()
    out = []
    for name in (f"c_{n}" if n[0].isdigit() else n for n in names):
        seen[name] += 1
        out.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    return out


def written_unit(text: str) -> str | None:
    """The unit a header or a cell names: `€`, `EUR`, `%`, `days`, `kg`. Only one named exactly counts: "EUR thousand"
    is none of these, and reading it as euros would be wrong by a factor. A sign that several currencies share stays a
    sign, `money:$`: which one it means is settled where the table is held (`Currency.settled`)."""
    word = text.strip().rstrip(".")
    if word in CURRENCIES or word in CURRENCY_SIGNS:
        codes = currencies(word)
        return f"money:{codes[0] if len(codes) == 1 else word}"
    if word.lower() in ("%", "percent", "per cent", "pct"):
        return "percent"
    if word.lower() in ("day", "days"):
        return "days"
    return f"quantity:{word}" if word in MEASURES else None


def _header_unit(header: Any, values: list[Any]) -> str | None:
    """The unit at the end of a header, "Amount (EUR)" or "rain_mm", when the column holds numbers."""
    if named := IN_BRACKETS.search(str(header or "")):
        unit = written_unit(named.group(1))
    else:
        ends = AT_THE_END.search(str(header or ""))
        unit = written_unit(ENDINGS.get(ends.group(1).lower(), "")) if ends else None
    numbers = [v for v in values if v is not None and v != ""]
    if unit is None or not numbers or not all(is_number(v) for v in numbers):
        return None
    # a spreadsheet holds a cell shown as 12% as 0.12: under "Rate (%)" such a column could be either
    return None if unit == "percent" and all(abs(v) <= 1 for v in numbers) else unit


def is_figure(text: str) -> bool:
    """Whether a cell or a word is a number as printed: "1,204", "(4.2)", "91%", "€12"."""
    return CELL.fullmatch(text.strip().removeprefix("(").removesuffix(")")) is not None


def _typed(rows: list[dict[str, Any]], column: str) -> str | None:
    """Turn a column of text into numbers when every filled cell is one (years and codes stay text); its unit, when
    all its cells carry the same one."""
    cells = [r[column] for r in rows if r[column] not in ("", None)]
    if not cells or not all(isinstance(c, str) for c in cells):
        if all(is_number(c) for c in cells):  # beside figures a blank is a missing figure, not a word
            for row in rows:
                row[column] = None if row[column] == "" else row[column]
        return None
    if any(isinstance(c, AsWritten) for c in cells):
        return None
    found = [CELL.fullmatch(c.strip()) for c in cells]
    if not all(found):
        return None
    marks = {(m["before"] or m["after"] or "") for m in found if m}
    if len(marks) > 1 or (marks == {""} and all(YEAR.fullmatch(c.strip()) for c in cells)):
        return None
    if any(CODE.match(m["number"]) for m in found if m):
        return None
    for row in rows:
        m = CELL.fullmatch((row[column] or "").strip())
        text = (m["sign"] or "") + m["number"].replace(",", "") if m else ""
        row[column] = None if not text else float(text) if "." in text else int(text)
    return written_unit(marks.pop())


def as_rows(header: Sequence[Any], lines: Sequence[Sequence[Any]], most: int
            ) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The first `most` lines under `header` as rows, and the units found in them."""
    width = min(max(len(header), *(len(line) for line in lines), 1), MAX_COLUMNS)
    names = column_names(header, width)
    rows = [dict(zip(names, [*line, *[""] * width][:width], strict=True)) for line in lines[:most]]
    units = {}
    for name, title in zip(names, [*header, *[""] * width], strict=False):
        if unit := _typed(rows, name) or _header_unit(title, [r[name] for r in rows]):
            units[name] = unit
    return rows, units
