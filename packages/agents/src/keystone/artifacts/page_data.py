"""The data of a small web app: held lists and figures under names of its own, with what the page needs to write a
figure as the answer does. `inside.js` reads it."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from keystone.artifacts.material import Column, Grid, Material
from keystone.core.display import DAYS, POINTS, Display, as_moment
from keystone.core.references import Resolved
from keystone.core.units import TIME_KINDS, addable, is_number, split
from keystone.core.words import phrase

SAFE_NUMBER = 2 ** 53
"""From here on JavaScript would show another whole number than the one that is held."""
STOPPED = phrase("This page stopped working: {}")
_MEASURES = (1.37, 2.9, 1.71, 3.3, 1.17, 2.3, 1.49)


@dataclass(frozen=True)
class Given:
    """One held list or figure, under the name the page knows it by."""

    name: str
    held: Grid | Resolved


def data_of(material: Material, given: Iterable[Given]) -> dict[str, Any]:
    """What the page is given: values as they are held, and how readers see them."""
    lists, figures = {}, {}
    for one in given:
        if isinstance(one.held, Grid):
            lists[one.name] = _list(one.held, material)
        else:
            value, unit = one.held.value, one.held.unit
            column = Column(one.name, one.name.replace("_", " ").capitalize(), unit, is_number(value))
            figures[one.name] = {"value": _plain(value)} | _about(column, [value], [material.number(value, unit)],
                                                                 material)
    return {"lists": lists, "figures": figures, "display": _rules(material.display)}


def _rules(display: Display) -> dict[str, Any]:
    kept = display.model_dump(include={"decimal_sep", "thousands_sep", "grouping", "money_scale", "auto_scale_from",
                                       "decimals", "null"})
    scales = sorted((s.model_dump() for s in display.money_scales), key=lambda s: -s["scale"])
    return {**kept, "money_scales": scales, "stopped": display.say(STOPPED),
            "said": {"points": [display.say(one) for one in POINTS], "days": [display.say(one) for one in DAYS]}}


def _list(grid: Grid, material: Material) -> dict[str, Any]:
    columns = [{"key": c.key} | _about(c, [r[c.key] for r in grid.rows], [row[n] for row in grid.shown], material)
               for n, c in enumerate(grid.columns)]
    return {"columns": columns, "rows": [[_plain(row[c.key]) for c in grid.columns] for row in grid.rows]}


def _about(column: Column, values: Sequence[Any], shown: Sequence[str], material: Material) -> dict[str, Any]:
    """What a column or figure is called and how it is written. A value that code writes otherwise than it is held (a
    date, a code with a name) has its text beside it."""
    display, (kind, detail) = material.display, split(column.unit)
    if kind == "money":
        detail = display.mark(detail)
    elif kind == "quantity" and detail:
        detail = display.quantity_words.get(detail, detail)
    known = column.numeric and kind != "clock"
    texts = {str(_plain(v)): text for v, text in zip(values, shown, strict=True)
             if v is not None and text != (material.number(v, column.unit) if known else str(_plain(v)))}
    return {"label": column.label, "unit": kind, "detail": detail, "texts": texts,
            "adds": column.numeric and addable(column.unit, column.unit)}


def _plain(value: Any) -> Any:
    """A value as JSON has it."""
    if value is None or isinstance(value, bool | str):
        return value
    if is_number(value) and value == value and abs(value) < SAFE_NUMBER:  # noqa: PLR0124 - NaN is not itself
        return value
    return None if isinstance(value, float) else str(value)


def varied(data: dict[str, Any], half: int) -> dict[str, Any]:
    """Other data of the same form: every other row, and every figure and day changed. Each by a measure of its own, so
    that a share or a growth worked out from them is another one too. No figure is what it was (0 and 1 may be)."""
    def other(value: Any, column: dict[str, Any], place: int) -> Any:
        turn = (place + 3 * half) % len(_MEASURES)
        if is_number(value):
            moved = value * _MEASURES[turn] + (3 if value >= 0 else -3)
            return round(moved) if isinstance(value, int) else round(moved, 4)
        if column["unit"] in TIME_KINDS and (day := as_moment(value)) is not None:
            return (day + timedelta(days=17 + 30 * half + 11 * turn)).isoformat()
        return value

    lists = {name: {"columns": [_untold(c) for c in one["columns"]],
                    "rows": [[other(v, c, n + 2 * m) for m, (v, c) in enumerate(zip(row, one["columns"], strict=True))]
                             for n, row in enumerate(one["rows"][half::2] or one["rows"])]}
             for name, one in data["lists"].items()}
    figures = {name: _untold(one) | {"value": other(one["value"], one, n)}
               for n, (name, one) in enumerate(data["figures"].items())}
    return data | {"lists": lists, "figures": figures}


def _untold(column: dict[str, Any]) -> dict[str, Any]:
    """Without the texts of days that are not in it any more."""
    return column | {"texts": {}} if column["unit"] in TIME_KINDS else column
