"""Units, times and totals: what is worked out, and what is known of a list."""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from keystone.core.holding import hold
from keystone.core.pack import Pack
from keystone.core.reconcile import gaps
from keystone.core.references import Resolved, resolve
from keystone.core.run import RunContext
from keystone.tools.arithmetic import bind_references
from keystone.tools.expressions import Evaluator, ExpressionError, Quantity
from keystone.tools.joins import join
from keystone.tools.rows import Order, Table

NAMES = {"price": Quantity(200, "money:USD"), "rate": Quantity(15, "percent"),
         "prices": Quantity([100, 200], "money:USD")}


@pytest.mark.parametrize(("expression", "value", "unit"), [
    ("price * rate / 100", 30, "money:USD"), ("rate * price / 100", 30, "money:USD"),
    ("price / 100 * rate", 30, "money:USD"), ("price * (rate / 100)", 30, "money:USD"),
    ("sum(prices * rate / 100)", 45, "money:USD"), ("price * rate", 3000, None),
    ("price / price * 100", 100, "percent"),
])
def test_a_percent_of_an_amount_is_in_its_unit(expression: str, value: float, unit: str | None) -> None:
    found = Evaluator(NAMES).run(expression)
    assert (found.value, found.unit) == (pytest.approx(value), unit)


def test_powers_of_powers_end_at_once() -> None:
    began = time.monotonic()
    with pytest.raises(ExpressionError):
        Evaluator().run("(((9**100)**100)**100)**20")
    assert time.monotonic() - began < 1
    assert Evaluator().run("1.05 ** 10").value == pytest.approx(1.628895)


def test_hours_are_those_that_pass_when_clocks_change() -> None:
    berlin = ZoneInfo("Europe/Berlin")
    names = {"a": Quantity(datetime(2026, 3, 28, 12, tzinfo=berlin), "datetime"),
             "b": Quantity(datetime(2026, 3, 29, 12, tzinfo=berlin), "datetime")}
    assert Evaluator(names).run("hours_between(a, b)").value == 23


@pytest.mark.parametrize(("total", "whole"), [(300, True), (2, True), (40, False)])
def test_a_total_that_adds_up_is_no_count_of_rows(total: int, whole: bool) -> None:
    ctx = RunContext()
    result = hold(ctx, {"rows": [{"sold": 100}, {"sold": 200}], "total": total})
    assert result.lists["rows"].complete is whole


def test_totals_of_two_tools_are_compared_by_what_each_calls_it() -> None:
    pack = Pack.model_validate({"manifest": {"name": "shop"}, "root": ".", "dictionary": {"tools": {
        "by_store": {"reconciles": [
            {"sum": "rows.sold", "equals": "month_total:sold", "when": {"month": "period"}}]}}}})
    ctx = RunContext()
    parts = hold(ctx, {"rows": [{"sold": 100}, {"sold": 200}]}, source="by_store", args={"month": "May"})
    april = hold(ctx, {"sold": 1}, source="month_total", args={"period": "April"})
    may = hold(ctx, {"sold": 350}, source="month_total", args={"period": "May"})
    assert [gap.summed for gap in gaps(parts, [april, may], pack, ctx.results)] == [300]
    assert list(gaps(parts, [april], pack, ctx.results)) == []


def _list(ctx: RunContext, ref: str) -> Resolved:
    found = resolve(ref, ctx.results)
    assert found is not None
    return found


def test_rows_without_a_key_are_named_when_both_lists_are_kept() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"id": "a", "sold": 1}]})
    hold(ctx, {"rows": [{"id": "a", "cost": 2}, {"id": None, "cost": 9}]})
    left = Table(_list(ctx, "p1.rows"))
    join(left, Table(_list(ctx, "p2.rows")), "id", "id", keep_both=True)
    assert any("1 rows" in caveat and "no id" in caveat for caveat in left.caveats)


def test_a_sum_over_the_first_rows_says_so() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"id": n, "sold": n} for n in range(5)]})
    table = Table(_list(ctx, "p1.rows"))
    table.order([Order(column="sold", descending=True)], 2)
    rows, units = table.held()
    hold(ctx, {"rows": rows}, kind="query", units=units, lists={"rows": table.info})
    *_, caveats = bind_references("sum({q1.rows.sold})", ctx)
    assert any("only the rows held" in caveat for caveat in caveats)
