"""Whether a number typed into the code decides its answer. A weight that keeps a solver's aims in order, or a start
value, has no source and needs none; a price or a limit does. Nothing in the code says which it is, but running it
again does: with the number halved and doubled, the answer stays as it was, or it doesn't. The code runs once more
unchanged first, for one that doesn't repeat itself shows nothing. Whatever can't be shown stays a doubt."""

from __future__ import annotations

import ast
import json
from typing import Any

from keystone.core.units import is_number
from keystone.sandbox.contract import WORKING
from keystone.sandbox.flow import Step, typed_numbers
from keystone.sandbox.session import Session

MOST_NUMBERS = 3
"""More than that is a model of the coder's own making, not a setting or two."""


class _Swap(ast.NodeTransformer):
    def __init__(self, number: float, by: float) -> None:
        self.number = number
        self.by = by

    def visit_Constant(self, node: ast.Constant) -> ast.Constant:
        value = node.value
        if not is_number(value) or float(value) != self.number:
            return node
        other: int | float = self.by
        return ast.Constant(int(other) if isinstance(value, int) and float(other).is_integer() else other)


def _with(steps: list[Step], number: float, by: float) -> list[Step]:
    return [step._replace(code=ast.unparse(_Swap(number, by).visit(ast.parse(step.code)))) for step in steps]


def _comparable(value: Any) -> Any:
    """An answer without what doesn't matter: the order of its rows, and the last digits of a float."""
    if isinstance(value, dict):
        return {k: _comparable(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((_comparable(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True, default=str))
    return float(f"{value:.12g}") if isinstance(value, float) else value


async def _answer(session: Session, steps: list[Step]) -> Any:
    """What these steps answer when they run again, as far as it can be compared: not how they say they did it."""
    made = await session.again([s.code for s in steps])
    return None if made is None else _comparable({k: v for k, v in made.items() if k not in WORKING})


async def undecisive(session: Session, steps: list[Step], typed: list[str], allowed: set[float]) -> list[str]:
    """Those of the `typed` numbers that the answer is shown not to depend on."""
    if not typed or len(typed) > MOST_NUMBERS:
        return []
    try:
        for step in steps:
            ast.parse(step.code)
    except SyntaxError:
        return []
    first = await _answer(session, steps)
    if first is None:
        return []
    found = []
    for text in typed:
        number = next((n for step in steps for n in _constants(step.code) if f"{n:g}" == text), None)
        if number is None:
            continue
        for by in (number / 2, number * 2) if number else (1.0, -1.0):
            changed = _with(steps, number, by)
            if text in typed_numbers(changed, allowed):  # it is written somewhere else too, as in a query's text
                break
            answer = await _answer(session, changed)
            if answer is None or answer != first:
                break
        else:
            found.append(text)
    return found


def _constants(code: str) -> list[float]:
    return [float(n.value) for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant)
            and is_number(n.value)]
