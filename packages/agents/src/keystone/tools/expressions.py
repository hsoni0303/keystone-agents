"""A small safe evaluator for arithmetic with units: numbers, names bound by the caller, + - * / ** %, unary minus,
comparisons and a few functions. No attributes, subscripts, calls to anything else, or imports. Used by `calculator`
(literals), `calculate` (references) and `query` (row formulas)."""

from __future__ import annotations

import ast
import math
import operator
import re
import statistics
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from keystone.core.display import MINUTES_A_DAY, as_moment, rounded
from keystone.core.errors import KeystoneError
from keystone.core.units import addable, comparable, is_number, kind_of, result_unit, split

MAX_POWER, MAX_BITS = 100, 1024
MAX_LENGTH = 2000
"""A model writes these: neither a huge power nor an endless formula may keep the process busy."""
MINUTES, HOURS = "quantity:min", "quantity:h"
A_HOUR = {MINUTES: 60, HOURS: 1, "days": 1 / 24}
"""How much of each measure of time an hour is."""
_CLOCK = re.compile(r"\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}(?!\d)")


@dataclass(frozen=True)
class Quantity:
    value: Any
    unit: str | None = None
    hundreds: int = 0
    """How often a typed 100 has multiplied it, less how often one has divided it: 100 * a / b is a percent."""
    hundredfold: str | None = None
    """An amount times a percent: the unit it is in once a typed 100 has divided it."""


class ExpressionError(KeystoneError):
    pass


def as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(str(value)).date()


def in_text(value: Any) -> Quantity | None:
    """A time of day, a day or a moment that is held as text: "19:30", "2026-01-31"; None for any other text."""
    if not isinstance(value, str):
        return None
    if said := _CLOCK.fullmatch(value):
        hour, minute = int(said[1]), int(said[2])
        return Quantity(hour * 60 + minute, "clock") if minute < 60 and hour * 60 + minute <= MINUTES_A_DAY else None
    if not _DAY.match(value) or as_moment(value) is None:
        return None
    return Quantity(value, "datetime" if len(value.strip()) > len("2026-01-31") else "date")


def _at(day: Quantity, time: Quantity) -> Quantity:
    if kind_of(time.unit) != "clock":
        raise ExpressionError("at() takes a day and a time of day", fix="write at({p1.day}, {p1.starts}), or "
                              "at({p1.day}, clock(19, 30))")
    begins = datetime.combine(as_date(day.value), datetime.min.time())
    return Quantity(begins + timedelta(minutes=time.value), "datetime")


def _moment(q: Quantity) -> datetime:
    if isinstance(q.value, datetime):
        return q.value
    text = str(q.value)
    if kind_of(q.unit) == "clock" or len(text) <= len("2026-01-31"):
        raise ExpressionError("hours_between() needs a day with its time", fix="join them first: "
                              "at({p1.day}, {p1.starts})")
    return datetime.fromisoformat(text)


def _hours_between(first: Quantity, second: Quantity) -> Quantity:
    """A moment without a time zone is one in the zone of the other."""
    a, b = _moment(first), _moment(second)
    a, b = a.replace(tzinfo=a.tzinfo or b.tzinfo), b.replace(tzinfo=b.tzinfo or a.tzinfo)
    if a.tzinfo is not None:  # within one time zone the difference would be the clock's, also when that changes
        a, b = a.astimezone(UTC), b.astimezone(UTC)
    return Quantity((b - a).total_seconds() / 3600, HOURS)


def _in_hours(q: Quantity) -> Quantity:
    if q.unit not in A_HOUR:
        raise ExpressionError("in_hours() takes a time in minutes, hours or days", fix="write in_hours(clock(18) - "
                              "clock(10)); for a time from now, hours_between(now, at({p1.day}, {p1.starts}))")
    return Quantity(q.value / A_HOUR[q.unit], HOURS)


def _numbers(args: tuple[Quantity, ...]) -> list[float]:
    values: list[float] = []
    for q in args:
        items = q.value if isinstance(q.value, list) else [q.value]
        found = [v for v in items if is_number(v)]
        if isinstance(q.value, list) and items and not found:
            what = "rows" if any(isinstance(v, dict) for v in items) else "no numbers"
            raise ExpressionError(f"that list holds {what}, so there is nothing to add up",
                                  fix="cite a column of numbers, e.g. {p2.rows.revenue}; count() counts rows")
        values.extend(found)
    return values


def _count(*args: Quantity) -> Quantity:
    """Rows or values, however many there are (missing values included: count what was returned)."""
    return Quantity(sum(len(q.value) if isinstance(q.value, list) else 1 for q in args), "count")


def _clock(hour: Quantity, minute: Quantity = Quantity(0)) -> Quantity:
    if not (0 <= hour.value <= 24 and 0 <= minute.value < 60):
        raise ExpressionError("there is no such time of day", fix="write clock(21) or clock(20, 30), of 24 hours")
    return Quantity(hour.value * 60 + minute.value, "clock")


def _moved(symbol: str, left: Quantity, right: Quantity, value: float) -> Quantity:
    """A time of day some minutes later or earlier, or the minutes from one to another."""
    if kind_of(left.unit) == kind_of(right.unit) and symbol == "-":
        return Quantity(value, MINUTES)
    by = right if kind_of(left.unit) == "clock" else left
    if by.unit in (None, MINUTES) and (symbol == "+" or (symbol == "-" and by is right)):
        return Quantity(value % MINUTES_A_DAY, "clock")
    raise ExpressionError("a time of day can only be moved by minutes, or taken from another",
                          fix="write clock(21) - 45, clock(9, 30) + hours(2), clock(18) - clock(10)")


def _one_unit(args: tuple[Quantity, ...]) -> str | None:
    """The unit that all of them share. Figures in different ones go into no sum, average or ranking."""
    units = list(dict.fromkeys(q.unit for q in args if q.unit))
    if "text" in map(kind_of, units):
        raise ExpressionError("these are codes, not amounts, so there is nothing to work out from them")
    if any(not addable(units[0], u) for u in units[1:]) and not {kind_of(u) for u in units} <= {"percent", "points"}:
        raise ExpressionError(f"these are in different units ({', '.join(units)})",
                              fix="work them out one unit at a time, or convert them first")
    return max(units, key=lambda u: split(u)[1] is not None, default=None)


def _sum(*args: Quantity) -> Quantity:
    unit = _one_unit(args)
    if kind_of(unit) in ("percent", "ratio"):
        raise ExpressionError("shares can't be summed: each is a share of its own whole",
                              fix="sum the parts and the wholes, then divide")
    return Quantity(math.fsum(_numbers(args)), unit)


def _stat(fn: Callable[[list[float]], float]) -> Callable[..., Quantity]:
    def run(*args: Quantity) -> Quantity:
        values = _numbers(args)
        if not values:
            raise ExpressionError("no numbers to work on")
        return Quantity(fn(values), _one_unit(args))

    return run


class TypedNumberError(ExpressionError):
    """A figure typed into an expression that may only use held ones."""

    def __init__(self, number: float, constants: set[float]) -> None:
        super().__init__(f"{number:g} is typed; use references to held figures", fix="only these may be typed: "
                         + ", ".join(f"{c:g}" for c in sorted(constants)))
        self.number = number


FUNCTIONS: dict[str, Callable[..., Quantity]] = {
    "abs": lambda q: Quantity(abs(q.value), q.unit),
    "round": lambda q, n=Quantity(0): Quantity(
        float(rounded(q.value, int(n.value))) if n.value >= 0 else round(q.value, int(n.value)), q.unit),
    "sqrt": lambda q: Quantity(math.sqrt(q.value), None),
    "min": _stat(min), "max": _stat(max), "sum": _sum, "avg": _stat(statistics.fmean),
    "mean": _stat(statistics.fmean), "median": _stat(statistics.median),
    "count": _count,
    "clock": _clock,
    "hours": lambda q: Quantity(q.value * 60, MINUTES),
    "minutes": lambda q: Quantity(q.value, MINUTES),
    "in_hours": _in_hours,
    "at": _at,
    "hours_between": _hours_between,
    "days_between": lambda a, b: Quantity((as_date(b.value) - as_date(a.value)).days, "days"),
}

_BINARY: dict[type[ast.operator], tuple[str, Callable[[Any, Any], Any]]] = {
    ast.Add: ("+", operator.add), ast.Sub: ("-", operator.sub), ast.Mult: ("*", operator.mul),
    ast.Div: ("/", operator.truediv), ast.Mod: ("%", operator.mod), ast.Pow: ("**", operator.pow),
}
_COMPARE: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}


def _in_order(left: Quantity, right: Quantity) -> tuple[Any, Any]:
    """Two values to compare. A day covers all its hours: 10 o'clock on the 31st is not after the 31st."""
    if left.unit and right.unit and not comparable(left.unit, right.unit) \
            and not {kind_of(left.unit), kind_of(right.unit)} <= {"date", "datetime"}:
        raise ExpressionError(f"can't compare {left.unit} with {right.unit}")
    if "date" in (kind_of(left.unit), kind_of(right.unit)) and left.unit and right.unit:
        return as_date(left.value), as_date(right.value)
    return left.value, right.value


def as_asked(q: Quantity, unit: str | None) -> Quantity:
    """A share in the unit it was asked in: 0.8 is 80%."""
    if unit == "percent" and q.unit == "ratio":
        return Quantity(q.value * 100, unit)
    return Quantity(q.value / 100, unit) if unit == "ratio" and q.unit == "percent" else q


class Hour(float):
    """An hour typed as clock(21): it may stand in its source as nine."""


def stands_among(typed: float, numbers: set[float]) -> bool:
    return typed in numbers or (isinstance(typed, Hour) and typed > 12 and typed - 12 in numbers)


def typed_numbers(node: ast.AST) -> Iterator[float]:
    """The figures typed into an expression. One that is only compared with, or the digits to round to, can't end up
    in the result as a figure."""
    if isinstance(node, ast.Constant) and is_number(node.value):
        yield float(node.value)
    parts = list(ast.iter_child_nodes(node))
    if isinstance(node, ast.Compare):
        parts = [p for p in parts if not isinstance(p.operand if isinstance(p, ast.UnaryOp) else p, ast.Constant)]
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "round":
        parts = parts[:2]
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "clock" and node.args:
        yield from map(Hour, typed_numbers(node.args[0]))
        parts = parts[2:]
    for part in parts:
        yield from typed_numbers(part)


class Evaluator:
    """Evaluates one expression. `names` binds identifiers; `constants` (when given) is the only set of literal
    numbers allowed, so figures can't be typed into a calculation."""

    def __init__(self, names: dict[str, Quantity] | None = None, *, constants: set[float] | None = None,
                 units: bool = True) -> None:
        self.names = names or {}
        self.constants = constants
        self.units = units

    def run(self, expression: str) -> Quantity:
        return self.evaluate(self.parse(expression))

    def parse(self, expression: str) -> ast.expr:
        """The expression, once its form, its names and the numbers typed in it are known to be good."""
        if len(expression) > MAX_LENGTH:
            raise ExpressionError("the expression is too long")
        try:
            tree = ast.parse(expression.strip(), mode="eval")
        except SyntaxError as exc:
            raise ExpressionError(f"not an expression: {exc.msg}", fix="write arithmetic like (a - b) / b * 100") \
                from exc
        called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and id(node) not in called and node.id not in self.names:
                raise ExpressionError(f"unknown name '{node.id}'",
                                      fix=f"known here: {', '.join(self.names) or 'none'}")
        if self.constants is not None:
            for number in typed_numbers(tree.body):
                if not stands_among(number, self.constants):
                    raise TypedNumberError(number, self.constants)
        return tree.body

    def evaluate(self, tree: ast.expr) -> Quantity:
        try:
            return self._eval(tree)
        except ZeroDivisionError as exc:
            raise ExpressionError("division by zero") from exc
        except (TypeError, ValueError, OverflowError) as exc:
            raise ExpressionError(f"can't compute: {exc}") from exc

    def _eval(self, node: ast.AST) -> Quantity:
        if isinstance(node, ast.Constant) and is_number(node.value):
            return Quantity(node.value, None)
        if isinstance(node, ast.Name):
            if node.id not in self.names:
                raise ExpressionError(f"unknown name '{node.id}'")
            named = self.names[node.id]
            return in_text(named.value) or named
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            inner = self._eval(node.operand)
            return Quantity(-inner.value if isinstance(node.op, ast.USub) else inner.value, inner.unit)
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            return self._binary(node)
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
            left, right = self._eval(node.left), self._eval(node.comparators[0])
            return Quantity(_COMPARE[type(node.ops[0])](*_in_order(left, right)), None)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS \
                and not node.keywords:
            return FUNCTIONS[node.func.id](*(self._eval(a) for a in node.args))
        raise ExpressionError(f"'{ast.unparse(node)}' is not allowed here",
                              fix=f"use numbers, + - * / ** %, and {', '.join(sorted(FUNCTIONS))}")

    def _binary(self, node: ast.BinOp) -> Quantity:
        symbol = _BINARY[type(node.op)][0]
        left, right = self._eval(node.left), self._eval(node.right)
        hundreds = {"*": _is_hundred(node.left) + _is_hundred(node.right), "/": -_is_hundred(node.right)}.get(symbol, 0)
        if isinstance(left.value, list) or isinstance(right.value, list):
            return self._each(node.op, left, right, hundreds)
        return self._apply(node.op, left, right, hundreds)

    def _each(self, op: ast.operator, left: Quantity, right: Quantity, hundreds: int) -> Quantity:
        """The same for every value of a column: with one figure, or with the value beside it in another column. Where
        either is missing there is none."""
        sizes = {len(q.value) for q in (left, right) if isinstance(q.value, list)}
        if len(sizes) > 1:
            raise ExpressionError("these lists are not equally long, so their values don't belong together",
                                  fix="take both columns from one list")
        a, b = ([replace(q, value=v) for v in q.value] if isinstance(q.value, list) else [q] * max(sizes)
                for q in (left, right))
        made = [self._apply(op, x, y, hundreds) if is_number(x.value) and is_number(y.value) else None
                for x, y in zip(a, b, strict=True)]
        known = next((q for q in made if q is not None), Quantity(None))
        return replace(known, value=[None if q is None else q.value for q in made])

    def _apply(self, op: ast.operator, left: Quantity, right: Quantity, hundreds: int) -> Quantity:
        symbol, fn = _BINARY[type(op)]
        if symbol == "**" and (abs(right.value) > MAX_POWER
                               or abs(right.value) * math.log2(abs(left.value) + 1) > MAX_BITS):
            raise ExpressionError("the power is too large")
        value = fn(left.value, right.value)
        if isinstance(value, complex) or (is_number(value) and not math.isfinite(value)):
            raise ExpressionError("the result is no ordinary number")
        if not self.units:
            return Quantity(value, None)
        if "clock" in (kind_of(left.unit), kind_of(right.unit)):
            return _moved(symbol, left, right, value)
        if symbol in ("+", "-"):
            if left.unit and right.unit and not addable(left.unit, right.unit) \
                    and not {kind_of(left.unit), kind_of(right.unit)} <= {"percent", "points"}:
                raise ExpressionError(f"can't {'add' if symbol == '+' else 'subtract'} {left.unit} and {right.unit}")
            return Quantity(value, result_unit(left.unit, right.unit, symbol),
                            left.hundreds if left.hundreds == right.hundreds else 0)
        if symbol not in ("*", "/"):
            return Quantity(value, left.unit)
        return _scaled(value, left, right, symbol, hundreds)


def _is_hundred(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and is_number(node.value) and node.value == 100


def _scaled(value: Any, left: Quantity, right: Quantity, symbol: str, hundreds: int) -> Quantity:
    """What a product or a quotient is in. A share times a typed 100 is a percent, wherever the 100 stands."""
    if left.hundredfold and symbol == "/" and hundreds == -1:
        return Quantity(value, left.hundredfold)
    if symbol == "*" and (rate := left if left.unit == "percent" else right).unit == "percent":
        amount = right if rate is left else left
        if amount.hundreds == -1:
            return Quantity(value, amount.unit)
        if amount.unit and amount.unit != "percent" and not hundreds:
            return Quantity(value, None, hundredfold=amount.unit)
    if symbol == "*":
        of_share = hundreds and {left.unit, right.unit} == {"ratio", None}
        unit = "ratio" if of_share else result_unit(left.unit, right.unit, "*")
        hundreds += left.hundreds + right.hundreds
    elif left.unit and right.unit and kind_of(left.unit) == kind_of(right.unit):
        alike = left.unit == right.unit or addable(left.unit, right.unit)
        if not alike and kind_of(left.unit) == "money":
            raise ExpressionError(f"can't divide {left.unit} by {right.unit}", fix="convert one of them first")
        unit, hundreds = "ratio" if alike else None, left.hundreds - right.hundreds
    else:
        unit, hundreds = result_unit(left.unit, right.unit, "/"), left.hundreds - right.hundreds + hundreds
    if unit == "ratio" and hundreds == 1:
        return Quantity(value, "percent")
    if unit == "percent" and hundreds == -1:
        return Quantity(value, "ratio")
    return Quantity(value, unit, hundreds)
