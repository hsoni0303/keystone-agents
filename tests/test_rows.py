"""Filtering, ranking and grouping held rows."""

from typing import Any

import pytest

from keystone.core.errors import KeystoneError
from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.tools.rows import Aggregate, Order, Table, Where, table


def rows_of(rows: list[dict[str, Any]], units: dict[str, str] | None = None) -> tuple[Table, Any]:
    ctx = RunContext()
    hold(ctx, {"rows": rows}, units=units or {})
    return table("{p1.rows}", ctx.results), ctx.results


@pytest.mark.parametrize(("op", "day", "ids"), [
    ("<=", "2026-01-31", [1, 2]), (">", "2026-01-31", [3]), ("<", "2026-01-31", [1]), (">=", "2026-01-31", [2, 3]),
    ("=", "2026-01-31", [2]), ("!=", "2026-01-31", [1, 3]), ("<=", "2026-01", [1, 2]),
    (">", "2026-01-31T09:00:00", [2, 3]),
])
def test_a_day_covers_all_its_hours(op: Any, day: str, ids: list[int]) -> None:
    data, results = rows_of([{"id": 1, "at": "2026-01-30T09:00:00"}, {"id": 2, "at": "2026-01-31 10:00:00"},
                             {"id": 3, "at": "2026-02-01T08:00:00"}])
    data.where([Where(column="at", op=op, value=day)], results)
    assert [r["id"] for r in data.rows] == ids


def test_numbers_held_as_text_rank_by_their_worth() -> None:
    data, _ = rows_of([{"rev": "900.00"}, {"rev": "10,200.50"}, {"rev": "3100"}])
    data.order([Order(column="rev")])
    assert [r["rev"] for r in data.rows] == ["10,200.50", "3100", "900.00"]


@pytest.mark.parametrize("values", [["12,50", "9,75"], ["31.01.2026", "02.02.2026"]])
def test_text_that_can_be_read_in_two_ways_is_not_ranked(values: list[str]) -> None:
    data, _ = rows_of([{"v": v} for v in values])
    with pytest.raises(KeystoneError, match="may be numbers or days"):
        data.order([Order(column="v")])


def test_names_and_dates_still_rank_as_text() -> None:
    data, _ = rows_of([{"n": "b", "d": "2026-01-02"}, {"n": "a", "d": "2026-01-10"}])
    data.order([Order(column="n", descending=False)])
    assert [r["n"] for r in data.rows] == ["a", "b"]
    data.order([Order(column="d")])
    assert [r["d"] for r in data.rows] == ["2026-01-10", "2026-01-02"]


def test_one_code_is_one_group() -> None:
    data, _ = rows_of([{"k": 7, "x": 1}, {"k": "7", "x": 2}, {"k": 7.0, "x": 3}])
    data.group(["k"], [Aggregate(fn="sum", column="x")])
    assert data.rows == [{"k": 7, "sum_x": 6}]


def test_codes_are_not_added_up() -> None:
    data, _ = rows_of([{"store": 101}, {"store": 102}], {"rows.store": "text"})
    with pytest.raises(KeystoneError, match="codes"):
        data.totals([Aggregate(fn="sum", column="store")])


def test_two_totals_need_two_names() -> None:
    data, _ = rows_of([{"a": 1, "b": 2}])
    with pytest.raises(KeystoneError, match="two result columns"):
        data.totals([Aggregate(fn="sum", column="a", name="n"), Aggregate(fn="sum", column="b", name="n")])
