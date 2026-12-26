"""`calculate` over held figures: units, columns and percents."""

import pytest

from keystone.core.display import figure
from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.testing.runtime import invoke_tool
from keystone.tools.arithmetic import calculate_tool, calculator_tool


@pytest.fixture
def ctx() -> RunContext:
    ctx = RunContext()
    hold(ctx, {"a": 80, "b": 100, "orders": 100, "ratio": 0.25, "rate": 12.5, "usd": 100, "eur": 90, "price": 1000,
               "km": 120, "h": 2},
         units={"a": "money:USD", "b": "money:USD", "orders": "count", "ratio": "ratio", "rate": "percent",
                "usd": "money:USD", "eur": "money:EUR", "price": "money:USD", "km": "quantity:km", "h": "quantity:h"})
    hold(ctx, {"rows": [{"price": 10, "tax": 2, "amt": 100, "orders": 1, "store": 101},
                        {"price": 20, "tax": 4, "amt": 200, "orders": 2, "store": 102}]},
         units={"rows[0].amt": "money:USD", "rows[1].amt": "money:EUR", "rows.orders": "count", "rows.store": "text"})
    return ctx


async def shown(ctx: RunContext, expression: str, **more: str) -> str:
    said = await invoke_tool(calculate_tool(), ctx, expression=expression, **more)
    if not said.artifact.get("result_ids"):
        return str(said.content)
    held = ctx.results.get(said.artifact["result_ids"][0])
    return figure(held.value["value"], held.units.get("value"))


@pytest.mark.parametrize(("expression", "reads"), [
    ("{p1.a} / {p1.b} * 100", "80%"),
    ("100 * {p1.a} / {p1.b}", "80%"),
    ("({p1.b} - {p1.a}) * 100 / {p1.a}", "25%"),
    ("{p1.a} / ({p1.b} / 100)", "80%"),
    ("{p1.a} / {p1.b}", "0.8"),
    ("{p1.orders} * {p1.ratio}", "25"),  # a held 100 is a figure, not the 100 of a percent
    ("{p1.price} * (1 + {p1.rate} / 100)", "$1,125"),
    ("{p1.price} * {p1.orders}", "$100,000"),
    ("{p1.km} / {p1.h}", "60"),
])
async def test_units(ctx: RunContext, expression: str, reads: str) -> None:
    assert await shown(ctx, expression) == reads


async def test_a_share_is_held_in_the_unit_it_is_asked_in(ctx: RunContext) -> None:
    assert await shown(ctx, "{p1.a} / {p1.b}", unit="percent") == "80%"
    assert await shown(ctx, "100 * {p1.a} / {p1.b}", unit="ratio") == "0.8"


@pytest.mark.parametrize(("expression", "reads"), [
    ("avg({p2.rows.price} * 2)", "30"),
    ("sum({p2.rows.price} * 2)", "60"),
    ("avg({p2.rows.price} + {p2.rows.tax})", "18"),
    ("max({p2.rows.price} + {p2.rows.tax})", "24"),
    ("sum({p2.rows.price} * {p2.rows.tax})", "100"),
    ("avg({p2.rows.orders})", "1.5"),
    ("sum({p2.rows.orders})", "3"),
])
async def test_a_column_is_reckoned_with_value_by_value(ctx: RunContext, expression: str, reads: str) -> None:
    assert await shown(ctx, expression) == reads


@pytest.mark.parametrize("expression", [
    "sum({p1.usd}, {p1.eur})", "avg({p1.usd}, {p1.eur})", "max({p1.usd}, {p1.eur})", "sum({p1.usd}, {p1.orders})",
    "{p1.usd} + {p1.eur}", "{p1.usd} / {p1.eur}", "sum({p2.rows.amt})", "sum({p2.rows.store})",
])
async def test_different_units_are_refused(ctx: RunContext, expression: str) -> None:
    assert (await shown(ctx, expression)).startswith("Can't compute")


async def test_columns_of_different_lengths_are_refused(ctx: RunContext) -> None:
    hold(ctx, {"rows": [{"x": 1}]})
    assert "not equally long" in await shown(ctx, "sum({p2.rows.price} + {p3.rows.x})")


async def test_a_missing_value_is_left_out_and_said(ctx: RunContext) -> None:
    hold(ctx, {"rows": [{"x": 1}, {"x": None}, {"x": 3}]})
    said = await invoke_tool(calculate_tool(), ctx, expression="avg({p3.rows.x} * 2)")
    held = ctx.results.get(said.artifact["result_ids"][0])
    assert held.value["value"] == 4
    assert any("left out" in c for c in held.caveats)


@pytest.mark.parametrize("expression", ["(-8) ** 0.5", "3 > 2", "1e308 * 10", "10 ** 100 ** 50"])
async def test_the_calculator_gives_ordinary_numbers_only(ctx: RunContext, expression: str) -> None:
    assert str((await invoke_tool(calculator_tool(), ctx, expression=expression)).content).startswith("Can't compute")


async def test_a_time_of_day_is_reckoned_with_itself_not_with_its_digits() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"leaves": "13:15", "lands": "15:45"}]})
    digits = await shown(ctx, "15*100+45 - (13*100+15)", quoted_from=["{p1.rows[0].leaves}", "{p1.rows[0].lands}"])
    assert "calculate with the times themselves" in digits
    assert await shown(ctx, "{p1.rows[0].lands} - {p1.rows[0].leaves}") == "150 min"


async def test_figures_from_several_letters_add_up() -> None:
    ctx = RunContext()
    for power in (9, 7):
        hold(ctx, {"text": f"We need {power} kW."}, outside=True)
    assert "quoted_from=['{p1.text}', '{p2.text}']" in await shown(ctx, "9 + 7", quoted_from="{p1.text}")
    assert await shown(ctx, "9 + 7", quoted_from="['{p1.text}', '{p2.text}']") == "16"


@pytest.mark.parametrize(("value", "unit", "reads"), [
    (9.25, "percent", "9.3%"), (2.675, "money:GBP", "£2.68"), (100.1 + 200.2 + 71.375, None, "371.68"),
    (-2.675, None, "-2.68"), (1e22, "count", "10" + ",000" * 7)])
def test_halves_go_up(value: float, unit: str | None, reads: str) -> None:
    assert figure(value, unit) == reads
