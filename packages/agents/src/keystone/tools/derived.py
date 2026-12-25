"""New columns for a held list, each made one way: a formula over the row's own columns and held figures, the band a
number falls in, or the week, month or quarter of a date."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from keystone.core.errors import KeystoneError
from keystone.core.pack import Calendar
from keystone.core.references import BRACED, resolve, unresolved_reason
from keystone.core.results import Results
from keystone.core.strict import Strict
from keystone.core.units import given_unit, is_number, normalize_unit
from keystone.tools.expressions import Evaluator, Quantity, as_asked, as_date
from keystone.tools.rows import UNIT, Table, columns_of
from keystone.tools.windows import fiscal_year, quarter_of, week


class Band(Strict):
    label: str
    ge: float | None = None
    gt: float | None = None
    le: float | None = None
    lt: float | None = None

    def holds(self, value: float) -> bool:
        return ((self.ge is None or value >= self.ge) and (self.gt is None or value > self.gt)
                and (self.le is None or value <= self.le) and (self.lt is None or value < self.lt))


DatePart = Literal["day", "week", "month", "quarter", "fiscal_year", "year"]


class Derive(Strict):
    """A new column, made one way: a `formula`, or from the column `of`: its `bands`, or the `part` of its date."""

    name: str
    formula: str | None = Field(None, description="Over this row's columns, and held figures by reference: price * "
                                                  "quantity, days_between(ordered, shipped), sales / {p1.total} * 100")
    unit: str | None = None
    of: str | None = Field(None, description="With bands: a number column. With part: a date column")
    part: DatePart | None = Field(None, description="The date's day, week, month, quarter or year, to group by")
    bands: list[Band] | None = Field(None, description="Ranges that don't overlap, in order: [{label: 'under 30', lt: "
                                                       "30}, {label: '30 and over', ge: 30}]")

    @model_validator(mode="after")
    def _one_way(self) -> Derive:
        ways = [w for w in ("formula", "part", "bands") if getattr(self, w)]
        if len(ways) != 1:
            raise ValueError(f"{self.name}: give one of formula, part or bands, not {' and '.join(ways) or 'none'}")
        if ways != ["formula"] and not self.of:
            raise ValueError(f"{self.name}: {ways[0]} needs `of`, the column it is made from")
        return self


def derive(data: Table, new: Derive, results: Results, typed: set[float] | None, calendar: Calendar) -> list[str]:
    """Add the column, and return the held figures it is made with. `typed`: the numbers a formula may have typed into
    it (None: any)."""
    if new.formula:
        return _formula(data, new, new.formula, results, typed)
    column = new.of or ""
    data.check([column])
    if new.bands:
        _bands(data, new, column, new.bands)
    elif new.part:
        _part(data, new, column, new.part, calendar)
    return []


def _bound(data: Table, formula: str, results: Results
           ) -> tuple[str, dict[str, str], dict[str, Quantity], list[str]]:
    """The formula with a plain name for all it uses, the column each name stands for, the held figures and their
    references."""
    known = columns_of(data.rows)
    names = {c: c for c in known if c.isidentifier()}
    held: dict[str, Quantity] = {}
    cited: list[str] = []

    def bind(match: Any) -> str:
        said = match.group(1).strip()
        name = f"_v{len(names) + len(held)}"
        if said in known:
            names[name] = said
            return name
        found = resolve(said, results)
        if found is None:
            raise KeystoneError(f"{{{said}}} is neither a column nor a held figure: {unresolved_reason(said, results)}",
                                fix=f"the columns are: {', '.join(known)}")
        if isinstance(found.value, list | dict):
            raise KeystoneError(f"{{{said}}} is not one figure", fix="cite one figure, or a column by its name")
        held[name] = Quantity(found.value, found.unit)
        cited.append(said)
        return name

    return BRACED.sub(bind, formula), names, held, cited


def _formula(data: Table, new: Derive, formula: str, results: Results, typed: set[float] | None
             ) -> list[str]:
    text, names, held, cited = _bound(data, formula, results)
    tree = Evaluator({**{n: Quantity(None) for n in names}, **held}, constants=typed).parse(text)
    failed: KeystoneError | None = None
    made: list[tuple[Any, str | None]] = []
    used = {q.unit for q in held.values()}
    for row in data.rows:
        own = {n: Quantity(row.get(c), row.get(UNIT + c, data.units.get(c))) for n, c in names.items()}
        used |= {q.unit for q in own.values()}
        try:
            outcome = Evaluator({**own, **held}).evaluate(tree)
            made.append((outcome.value, outcome.unit))
        except KeystoneError as exc:
            failed = exc
            made.append((None, None))
    if failed is not None and all(value is None for value, _ in made):
        raise failed
    given = given_unit(normalize_unit(new.unit), used) if new.unit else None
    if new.unit and given is None and not any(unit for _, unit in made):
        raise KeystoneError(f"'{new.unit}' is not a unit",
                            fix="write a currency's code, percent, days or quantity:kg, or no unit")
    made = [(q.value, q.unit) for q in (as_asked(Quantity(*one), given) for one in made)]
    data.add(new.name, made, given, formula)
    return cited


def _bands(data: Table, new: Derive, column: str, bands: list[Band]) -> None:
    labels = [b.label for b in bands]
    if len(set(labels)) != len(labels):
        raise KeystoneError(f"{new.name}: two bands have one label", fix="give each band its own")
    made: list[tuple[Any, str | None]] = []
    outside = []
    for row in data.rows:
        value = row.get(column)
        if value is not None and not is_number(value):
            raise KeystoneError(f"'{column}' isn't a number in every row: {value!r}",
                                fix="leave those rows out with a condition (not_in) in a query of its own first")
        within = [b.label for b in bands if value is not None and b.holds(value)]
        if len(within) > 1:
            raise KeystoneError(f"{new.name}: {value} is in {' and '.join(within)}",
                                fix="start each band where the one before it ends: le 30, then gt 30")
        if not within and value is not None:
            outside.append(value)
        made.append((within[0] if within else None, None))
    data.ranks[new.name] = labels
    data.add(new.name, made, None, f"bands of {column}" + (
        f" ({len(outside)} values from {min(outside):g} to {max(outside):g} are in none)" if outside else ""))


def _part(data: Table, new: Derive, column: str, part: DatePart, calendar: Calendar) -> None:
    made: list[tuple[Any, str | None]] = []
    for row in data.rows:
        value = row.get(column)
        try:
            made.append((_label(value, part, calendar) if value not in (None, "") else None, None))
        except ValueError:
            raise KeystoneError(f"'{column}' isn't a date in every row: {value!r}",
                                fix="dates are written 2026-01-31") from None
    data.ranks[new.name] = sorted({v for v, _ in made if v is not None})
    data.add(new.name, made, "date" if part in ("day", "week") else None,
             f"the {part.replace('_', ' ')} of {column}" + (", by the day it starts" if part == "week" else ""))


def _label(value: Any, part: DatePart, calendar: Calendar) -> str:
    """A part of a date, written so that it sorts in time."""
    day = as_date(value)
    if part == "day":
        return day.isoformat()
    if part == "week":
        return week(day, calendar).start.isoformat()
    if part in ("month", "year"):
        return f"{day:%Y-%m}" if part == "month" else f"{day:%Y}"
    name, number = quarter_of(day, calendar)
    year = fiscal_year(name, calendar).label
    return year if part == "fiscal_year" else f"{year} Q{number}"
