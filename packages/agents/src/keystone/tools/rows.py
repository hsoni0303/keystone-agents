"""Working on held rows: filter, derive, group, aggregate, rank and join. What data really holds is met on purpose
(numbers beside "n/a", codes that are text in one list and numbers in the other, empty keys, rows in different units):
a question it can't answer is refused with what to change, never answered with an empty or wrong list.

`Table` says in words what was done to it (`did`): the model reads it with the result, and the record keeps it."""

from __future__ import annotations

import operator
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from difflib import get_close_matches
from typing import Any, Literal

from pydantic import Field

from keystone.core.display import as_number
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED, Resolved, is_whole, list_info, resolve, unit_of, unresolved_reason
from keystone.core.results import ListInfo, Results
from keystone.core.strict import Strict
from keystone.core.units import addable, comparable, is_number, kind_of

Op = Literal["=", "!=", ">", ">=", "<", "<=", "in", "not_in", "contains", "starts_with", "is_null", "not_null"]
Fn = Literal["sum", "avg", "min", "max", "count", "count_distinct", "median", "p10", "p25", "p75", "p90"]
Row = dict[str, Any]

_ORDER: dict[str, Callable[[Any, Any], Any]] = {">": operator.gt, ">=": operator.ge, "<": operator.lt,
                                                 "<=": operator.le}
_MATH: dict[str, Callable[[list[float]], float]] = {"sum": sum, "avg": statistics.fmean, "min": min, "max": max,
                                                     "median": statistics.median}
_DATE = re.compile(r"\d{4}-\d\d(?:-\d\d(?:[T ].*)?)?")
_FIGURE_LIKE = re.compile(r"[-+]?\d[\d.,/\s]*")
"""Text that is a number or a day in some country's writing: in the order of the alphabet it would rank wrongly."""
VALUES_SHOWN = 5
"""Of a column, when a condition fits none of its rows."""
_OF_ALL = frozenset(("all", "total", "sum", "overall", "average", "avg", "mean", "median", "min", "max", "count",
                     "number", "of", "other", "rows"))
"""Words of a name that say it is over everything, though a row may be called so too."""
UNIT = "\x1funit of "
"""Rows whose units differ carry each one's unit beside its figure, under a name no column has."""


class Where(Strict):
    column: str
    op: Op = "="
    value: Any = Field(None, description="A value of the column's type, or a held figure by its reference: {p1.total}. "
                                         "A held column goes with in / not_in: {p2.rows.id}")


class Aggregate(Strict):
    fn: Fn
    column: str | None = Field(None, description="Not needed for count")
    name: str | None = None

    @property
    def called(self) -> str:
        return self.name or (f"{self.fn}_{self.column}" if self.column else self.fn)


class Order(Strict):
    column: str
    descending: bool = True


def _as_number(value: Any) -> float | None:
    if is_number(value):
        return float(value)
    try:
        return float(str(value).replace(",", "")) if isinstance(value, str) else None
    except ValueError:
        return None


def key_of(value: Any) -> str | None:
    """A code as text, so `7`, `7.0` and "7" are one key; an empty one is no key."""
    if value is None or value == "":
        return None
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()


def _days_alike(value: Any, wanted: str) -> str | None:
    """A date held as text, as finely as `wanted` says its own: the 31st covers all its hours."""
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return None
    return value.replace(" ", "T", 1)[:len(wanted)] if len(wanted) <= len("2026-01-31") else value.replace(" ", "T", 1)


def _ranked_by(column: str, values: list[Any]) -> Callable[[Any], Any]:
    """What a column's values are put in order by: numbers held as text by what they are worth."""
    if all(map(is_number, values)):
        return lambda v: v
    if values and all(is_number(v) or (isinstance(v, str) and as_number(v) is not None) for v in values):
        return lambda v: v if is_number(v) else as_number(v)
    if not all(isinstance(v, str) for v in values):
        raise KeystoneError(f"can't rank by '{column}': it holds {_quoted(values)}",
                            fix="leave out the rows that aren't figures with a condition (not_in)")
    if values and all(_FIGURE_LIKE.fullmatch(v.strip()) and not _DATE.fullmatch(v) for v in values):
        raise KeystoneError(f"can't rank by '{column}': it holds text that may be numbers or days ({_quoted(values)})",
                            fix="numbers are written 1234.5, and dates 2026-01-31")
    return lambda v: v


def columns_of(rows: Iterable[Row]) -> list[str]:
    return list(dict.fromkeys(c for r in rows for c in r if not c.startswith(UNIT)))


def _quoted(values: Iterable[Any]) -> str:
    shown = list(dict.fromkeys(map(repr, values)))
    more = len(shown) - VALUES_SHOWN
    return ", ".join(shown[:VALUES_SHOWN]) + (f" and {more} more" if more > 0 else "")


def _named_once(names: Iterable[str]) -> None:
    if twice := [n for n, times in Counter(names).items() if times > 1]:
        raise KeystoneError(f"two result columns are called '{twice[0]}'", fix="give the aggregate its own name")


def _words_of(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def _stands_in(words: list[str], name: list[str]) -> bool:
    return any(name[i:i + len(words)] == words for i in range(len(name) - len(words) + 1))


class Table:
    """A held list being worked on: a copy of its rows, the units of its columns, whether it is whole, and what was
    done to it so far."""

    def __init__(self, found: Resolved) -> None:
        self.rows: list[Row] = [dict(r) if isinstance(r, dict) else {"value": r} for r in found.value]
        self.units: dict[str, str] = {}
        self.whole = is_whole(found)
        self.caveats = list(found.result.caveats)
        self.source = found.ref
        info = list_info(found)
        self.first = info.first if info is not None else None
        self.left_out = 0
        if info is not None and info.first is not None and info.total is not None:
            self.whole, self.left_out = True, info.total - len(self.rows)
        self.did: list[str] = []
        self.ranks: dict[str, list[str]] = {}
        for column in columns_of(self.rows):
            stated = [unit_of(found.result, [*found.path, i, column]) for i in range(len(self.rows))]
            if len(set(stated)) == 1:
                self._unit(column, stated[0])
            else:
                for row, unit in zip(self.rows, stated, strict=True):
                    row[UNIT + column] = unit

    def _unit(self, column: str, unit: str | None) -> None:
        self.units.pop(column, None)
        if unit:
            self.units[column] = unit

    def check(self, wanted: Iterable[str | None], rows: list[Row] | None = None) -> None:
        """Refuse a column no row has: read as empty, it would give a wrong answer without a word."""
        known = columns_of(self.rows if rows is None else rows)
        unknown = [c for c in wanted if c and c not in known]
        if known and unknown:
            raise KeystoneError(f"no column '{unknown[0]}'", fix=f"the columns are: {', '.join(known)}")

    @property
    def info(self) -> ListInfo:
        """How the rows stand to the list they came from."""
        n = len(self.rows)
        if not self.whole:
            return ListInfo(returned=n, truncated=True)
        return ListInfo(returned=n, total=n + self.left_out, first=self.first if self.left_out else None)

    def _count_on(self) -> None:
        """What follows is about the rows held: over the first rows of a list, it isn't about the whole list."""
        if self.left_out:
            self.whole, self.left_out = False, 0

    def held(self) -> tuple[list[Row], dict[str, str]]:
        """The rows as they are held, and every unit: a column's, or a cell's where a column's rows differ."""
        units = dict(self.units)
        rows = []
        for i, row in enumerate(self.rows):
            units.update({f"rows[{i}].{c.removeprefix(UNIT)}": u for c, u in row.items() if c.startswith(UNIT) and u})
            rows.append({c: v for c, v in row.items() if not c.startswith(UNIT)})
        return rows, units

    # --- conditions ---

    def where(self, conditions: Sequence[Where], results: Results) -> None:
        self.check(c.column for c in conditions)
        if conditions:
            self._count_on()
        before = len(self.rows)
        for condition in conditions:
            kept = [r for r, yes in zip(self.rows, self._matches(condition, results), strict=True) if yes]
            if self.rows and not kept and condition.op in ("=", "in", "contains", "starts_with"):
                self.did.append(self._nothing_like(condition))
            self.rows = kept
        if conditions:
            said = " and ".join(f"{c.column} {c.op}" + ("" if c.op.endswith("null") else f" {c.value!r}")
                                for c in conditions)
            self.did.append(f"{len(self.rows)} of {before} rows match {said}")

    def _nothing_like(self, condition: Where) -> str:
        held = list(dict.fromkeys(str(r[condition.column]) for r in self.rows if r.get(condition.column) is not None))
        wanted = condition.value if isinstance(condition.value, list) else [condition.value]
        folded = [h.casefold() for h in held]
        close = {n for w in wanted for n in get_close_matches(str(w).casefold(), folded, n=3)}
        near = [h for h in held if h.casefold() in close]
        return (f"no row has {condition.column} {condition.op} {condition.value!r}; the column holds "
                f"{_quoted(near or held) or 'nothing'}")

    def _wanted(self, condition: Where, value: Any, results: Results) -> Any:
        """A condition's value: as written, or the held figure or column it refers to."""
        if not isinstance(value, str) or not BRACED.fullmatch(value.strip()):
            return value
        found = resolve(value.strip(), results)
        if found is None:
            raise KeystoneError(unresolved_reason(value.strip(), results))
        unit = self.units.get(condition.column)
        if found.unit and unit and not comparable(found.unit, unit):
            raise KeystoneError(f"{value} is in {found.unit} and '{condition.column}' in {unit}: "
                                "they can't be compared")
        return found.value

    def _matches(self, condition: Where, results: Results) -> list[bool]:
        column, op = condition.column, condition.op
        values = [r.get(column) for r in self.rows]
        if op in ("is_null", "not_null"):
            return [(v is None) is (op == "is_null") for v in values]
        if condition.value is None:
            raise KeystoneError(f"'{column} {op}' needs a value", fix="for a missing value use is_null")
        if op in ("in", "not_in"):
            given = condition.value if isinstance(condition.value, list) else [condition.value]
            wanted: set[str | None] = set()
            for one in (self._wanted(condition, g, results) for g in given):
                wanted |= {key_of(w) for w in (one if isinstance(one, list) else [one])}
            return [v is not None and (key_of(v) in wanted) is (op == "in") for v in values]
        one = self._wanted(condition, condition.value, results)
        if isinstance(one, list | dict):
            raise KeystoneError(f"'{column} {op}' takes one value, not a list", fix="use in or not_in with a list")
        if op in ("contains", "starts_with"):
            text = str(one).casefold()
            return [v is not None and (text in str(v).casefold() if op == "contains"
                                       else str(v).casefold().startswith(text)) for v in values]
        if op in ("=", "!=") and isinstance(one, str) and _DATE.fullmatch(one):
            return [v is not None and ((_days_alike(v, one) or key_of(v)) == one.replace(" ", "T", 1)) is (op == "=")
                    for v in values]
        if op in ("=", "!="):
            return [v is not None and (key_of(v) == key_of(one)) is (op == "=") for v in values]
        return self._ordered(column, op, one, values)

    @staticmethod
    def _ordered(column: str, op: str, wanted: Any, values: list[Any]) -> list[bool]:
        """Numbers are compared with numbers and dates with dates: a "n/a" among figures is neither more nor less."""
        number = _as_number(wanted)
        if number is not None and any(map(is_number, values)):
            return [is_number(v) and bool(_ORDER[op](v, number)) for v in values]
        if isinstance(wanted, str) and _DATE.fullmatch(wanted) and any(isinstance(v, str) and _DATE.fullmatch(v)
                                                                       for v in values):
            day = wanted.replace(" ", "T", 1)
            return [(own := _days_alike(v, day)) is not None and bool(_ORDER[op](own, day)) for v in values]
        raise KeystoneError(f"'{column} {op} {wanted!r}' can't be said: the column holds "
                            f"{_quoted(v for v in values if v is not None) or 'nothing'}",
                            fix="more and less compare numbers, or dates written 2026-01-31")

    def add(self, name: str, made: Sequence[tuple[Any, str | None]], unit: str | None, said: str) -> None:
        """A new column, from each row's value and its unit; `unit` is the column's when no value brings one."""
        units = list(dict.fromkeys(u for value, u in made if value is not None and u))
        for row, (value, own) in zip(self.rows, made, strict=True):
            row[name] = value
            row.pop(UNIT + name, None)
            if len(units) > 1:
                row[UNIT + name] = own
        self._unit(name, None if len(units) > 1 else units[0] if units else unit)
        empty = sum(value is None for value, _ in made)
        self.did.append(f"{name} = {said}" + (f", empty in {empty} of {len(made)} rows" if empty else ""))

    # --- groups and aggregates ---

    def _figures(self, rows: list[Row], agg: Aggregate) -> tuple[list[Any], str | None]:
        """The figures an aggregate works on and their one unit."""
        column = agg.column
        if not column:
            raise KeystoneError(f"{agg.fn} needs a column")
        values = [r[column] for r in rows if r.get(column) is not None]
        other = [v for v in values if not is_number(v)]
        if other and agg.fn in ("min", "max") and all(isinstance(v, str) and _DATE.fullmatch(v) for v in values):
            kinds = {7: None, 10: "date"}
            return values, self.units.get(column) or kinds.get(len(max(values, key=len)), "datetime")
        if other:
            raise KeystoneError(f"'{column}' isn't a number in every row: {_quoted(other)}",
                                fix="leave those rows out with a condition (not_in), or say it can't be added up")
        if kind_of(self.units.get(column)) == "text":
            raise KeystoneError(f"'{column}' holds codes, not amounts: there is no {agg.fn} of them",
                                fix="count or count_distinct counts them")
        units = list(dict.fromkeys(r.get(UNIT + column, self.units.get(column)) for r in rows
                                   if r.get(column) is not None))
        if any(not addable(units[0], u) and u != units[0] for u in units):
            raise KeystoneError(f"'{column}' is in different units ({', '.join(map(str, units))}): they don't go "
                                f"into one {agg.fn}", fix="group by the column that sets the unit, or keep one unit")
        return values, units[0] if units else self.units.get(column)

    def _aggregate(self, rows: list[Row], agg: Aggregate) -> tuple[Any, str | None]:
        if agg.fn == "count":
            return len(rows) if not agg.column else sum(r.get(agg.column) is not None for r in rows), "count"
        if agg.fn == "count_distinct":
            return len({key_of(r.get(agg.column or "")) for r in rows} - {None}), "count"
        values, unit = self._figures(rows, agg)
        if agg.fn == "sum" and kind_of(unit) in ("percent", "ratio"):
            raise KeystoneError(f"'{agg.column}' holds shares of different wholes; summing them means nothing",
                                fix="sum the parts and the wholes, then divide with calculate")
        if not values:
            return None, unit
        if agg.fn.startswith("p"):
            cuts = statistics.quantiles(values, n=100, method="inclusive") if len(values) > 1 else values * 99
            return cuts[int(agg.fn[1:]) - 1], unit
        return _MATH[agg.fn](values), unit

    def _note_gaps(self, aggregates: Iterable[Aggregate]) -> None:
        for column in dict.fromkeys(a.column for a in aggregates if a.column and not a.fn.startswith("count")):
            if gaps := sum(r.get(column) is None for r in self.rows):
                self.did.append(f"'{column}' is missing in {gaps} of {len(self.rows)} rows, which are left out of it")

    def _names_hold(self, aggregates: Iterable[Aggregate]) -> None:
        """Refuse a figure over several things that is called after one of them: a reader takes "harbour" for the
        harbour's own."""
        for agg in aggregates:
            called, own = _words_of(agg.name or ""), _words_of(agg.column or "")
            for column in columns_of(self.rows) if called else ():
                held = {v for r in self.rows if isinstance(v := r.get(column), str)}
                for value in held if len(held) > 1 else ():
                    words = _words_of(value)
                    if words and not set(words) <= {*own, *_OF_ALL} and _stands_in(words, called):
                        raise KeystoneError(
                            f"'{agg.name}' would be taken for {value}'s own figure, and it is over {len(held)} "
                            f"values of '{column}'",
                            fix=f"keep the rows of {value} with a condition on '{column}', or give it a name that "
                                "says what it is over")

    def totals(self, aggregates: Sequence[Aggregate]) -> tuple[Row, dict[str, str]]:
        """The aggregates over every row."""
        self.check(a.column for a in aggregates)
        _named_once(a.called for a in aggregates)
        self._names_hold(aggregates)
        self._count_on()
        self._note_gaps(aggregates)
        made = {a.called: self._aggregate(self.rows, a) for a in aggregates}
        return {n: v for n, (v, _) in made.items()}, {n: u for n, (_, u) in made.items() if u}

    def group(self, by: Sequence[str], aggregates: Sequence[Aggregate]) -> None:
        self.check([*by, *(a.column for a in aggregates)])
        wanted = list(aggregates) or [Aggregate(fn="count", name="rows")]
        _named_once([*by, *(a.called for a in wanted)])
        if any(isinstance(r.get(c), list | dict) for r in self.rows for c in by):
            raise KeystoneError(f"can't group by {', '.join(by)}: a row holds a list or a group there",
                                fix="group by a column with one value a row")
        self._names_hold(wanted)
        self._count_on()
        self._note_gaps(wanted)
        groups: dict[tuple[Any, ...], list[Row]] = defaultdict(list)
        for row in self.rows:
            groups[tuple(key_of(row.get(c)) for c in by)].append(row)
        before, rows = len(self.rows), []
        found: dict[str, list[str | None]] = {a.called: [] for a in wanted}
        for members in groups.values():
            row = {c: members[0].get(c) for c in by}
            for agg in wanted:
                row[agg.called], unit = self._aggregate(members, agg)
                found[agg.called].append(unit)
            rows.append(row)
        for column in reversed([c for c in by if c in self.ranks]):  # bands from low to high, months in time
            rows.sort(key=lambda r, c=column: (r[c] is None, self.ranks[c].index(r[c]) if r[c] else 0))  # type: ignore[misc]
        self.rows, self.units = rows, {c: u for c, u in self.units.items() if c in by}
        for name, units in found.items():
            if len(set(units)) == 1:
                self._unit(name, units[0])
            else:
                for row, unit in zip(rows, units, strict=True):
                    row[UNIT + name] = unit
        self.did.append(f"{before} rows in {len(rows)} groups by {', '.join(by)}")

    # --- order, columns ---

    def order(self, by: Sequence[Order], top: int | None = None) -> None:
        self.check(o.column for o in by)
        for order in reversed(by):
            present = [r for r in self.rows if r.get(order.column) is not None]
            worth = _ranked_by(order.column, [r[order.column] for r in present])
            units = list(dict.fromkeys(r.get(UNIT + order.column) for r in present))
            if any(not comparable(units[0], u) or u != units[0] for u in units[1:]):
                raise KeystoneError(f"can't rank by '{order.column}': its rows are in different units "
                                    f"({', '.join(map(str, units))})", fix="keep the rows of one unit")
            present.sort(key=lambda r, c=order.column, w=worth: w(r[c]), reverse=order.descending)  # type: ignore[misc]
            self.rows = present + [r for r in self.rows if r.get(order.column) is None]
        if top is not None and top < 1:
            raise KeystoneError("top is at least 1")
        ranked = ("-" if by[0].descending else "") + by[0].column if by else self.first or ""
        if top is None or top >= len(self.rows):
            return
        self.first = ranked if not self.left_out or ranked == self.first else ""
        last, following = self.rows[top - 1], self.rows[top]
        tie = by and all(last.get(o.column) == following.get(o.column) for o in by)
        self.left_out += len(self.rows) - top
        self.did.append(f"the first {top} of {len(self.rows)}" + ("" if by else " as they are listed")
                        + (", with more rows equal to the last one" if tie else ""))
        self.rows = self.rows[:top]

    def pick(self, columns: Sequence[str]) -> None:
        self.check(columns)
        self.rows = [{**{c: r.get(c) for c in columns},
                      **{UNIT + c: r[UNIT + c] for c in columns if UNIT + c in r}} for r in self.rows]
        self.units = {c: u for c, u in self.units.items() if c in columns}


def references_in(conditions: Sequence[Where]) -> list[str]:
    """The held figures conditions compare with."""
    return [v.strip() for c in conditions for v in (c.value if isinstance(c.value, list) else [c.value])
            if isinstance(v, str) and BRACED.fullmatch(v.strip())]


def table(ref: str, results: Results) -> Table:
    found = resolve(ref, results)
    if found is None:
        raise KeystoneError(unresolved_reason(ref, results))
    if not isinstance(found.value, list):
        raise KeystoneError(f"{{{found.ref}}} is not a list", fix="name a list, e.g. {p1.rows}")
    return Table(found)
