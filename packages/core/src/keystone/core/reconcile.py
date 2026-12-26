"""Whether figures that say the same are the same: a list's column against the total its pack says it adds up to, and
one figure against another. Code decides it, wherever it is asked."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from decimal import Decimal
from typing import NamedTuple

from keystone.core.pack import FigureRules, Identity, Pack
from keystone.core.references import Resolved, is_whole, resolve
from keystone.core.results import Result, Results
from keystone.core.units import is_number

FLOAT_NOISE = 1e-12
"""What adding many floats in another order can change, relative to the total."""


class Gap(NamedTuple):
    """A column whose sum isn't the total it should be."""

    column: Resolved
    total: Resolved
    summed: float


def equal(a: float, b: float) -> bool:
    """Equal but for what floats lose on the way."""
    return abs(a - b) <= FLOAT_NOISE * max(abs(a), abs(b), 1)


def precision(figure: float) -> float:
    """Half a unit in the last place the figure is given to: 180.4 is as good as 180.3913, and 306 as 306.4."""
    exponent = Decimal(repr(figure)).as_tuple().exponent
    last = exponent if isinstance(exponent, int) else 0
    return max(0.5 * 10.0 ** last, FLOAT_NOISE * abs(figure))


def same(worked_out: float, figure: float, rules: FigureRules | None = None) -> bool:
    """Whether a figure worked out here is the one its source gives, as closely as that one is given, or as the pack
    allows."""
    rules = rules or FigureRules()
    allowed = max(precision(figure), rules.tolerance_absolute, abs(figure) * rules.tolerance_relative)
    return abs(worked_out - figure) <= allowed


def gaps(parts: Result, among: Iterable[Result], pack: Pack, results: Results) -> Iterator[Gap]:
    """Where the lists of `parts` don't add up to the totals the pack declares, each looked for `among` these results:
    in the same one (`equals: total`) or another tool's (`equals: other_tool:total`) read with the same `when`."""
    entry = pack.dictionary.tools.get(parts.source or "")
    for identity in entry.reconciles if entry else []:
        if (gap := _gap(parts, identity, among, pack.figures, results)) is not None:
            yield gap


def _gap(parts: Result, identity: Identity, among: Iterable[Result], rules: FigureRules, results: Results
         ) -> Gap | None:
    tool, _, name = identity.equals.rpartition(":")
    whole = parts if not tool else next((r for r in among if r.source == tool and all(
        r.args.get(theirs) == parts.args.get(own) for own, theirs in identity.when.items())), None)
    column = resolve(f"{parts.id}.{identity.sum}", results)
    total = resolve(f"{whole.id}.{name}", results) if whole else None
    if column is None or total is None or not isinstance(column.value, list) or not is_whole(column) \
            or not is_number(total.value):
        return None
    summed = sum(v for v in column.value if is_number(v))
    return None if same(summed, total.value, rules) else Gap(column, total, summed)
