"""`calculator` (arithmetic on numbers the person gave; any other it used is said with the result) and `calculate`
(arithmetic over references, G2/G3: typed figures are refused, units are checked). Both hold what they work out, so
answers can cite it."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from langchain_core.tools import BaseTool

from keystone.core.clock import today, zone
from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.references import BRACED, Resolved, is_whole, resolve, unit_of, unresolved_reason
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.units import given_unit, is_number, normalize_unit
from keystone.tools.expressions import (
    A_HOUR,
    Evaluator,
    ExpressionError,
    Quantity,
    as_asked,
    in_text,
    typed_numbers,
)
from keystone.tools.meta import register_tool
from keystone.tools.typed import cannot
from keystone.verify.typed import DEFAULT_CONSTANTS, Quoted, allowed_numbers


@register_tool("calculator")
def calculator_tool() -> BaseTool:
    async def calculator(expression: str, runtime: Runtime) -> tuple[str, dict[str, Any]]:
        """Work out arithmetic on numbers: + - * / ** %, round, abs, sqrt, min, max, sum, avg. The result is held:
        cite it as {cN.value}."""
        ctx = current(runtime)
        working = Evaluator(units=False)
        try:
            tree = working.parse(expression)
            value = working.evaluate(tree).value
        except ExpressionError as exc:
            return refused(f"Can't compute: {exc.advice}")
        if not is_number(value):
            return refused("Can't compute: the expression must give a number.")
        given = allowed_numbers(ctx, messages_of(runtime), DEFAULT_CONSTANTS, None)
        own = [f"{n:g}" for n in dict.fromkeys(typed_numbers(tree))
               if n not in given and round(n * 100, 9) not in given]  # 17% is typed as 0.17
        caveats = [f"worked out with numbers the agent put in itself: {', '.join(own)}"] if own else []
        result = hold(ctx, {"value": value}, kind="calculation", source="calculator", args={"expression": expression},
                      caveats=caveats, lists={})
        return view_of(ctx, result)

    return own_tool(calculator, holds=True)


def _left_out(ref: str, values: list[Any]) -> str | None:
    """What a column holds beside figures: a sum leaves it out, and says so."""
    other = [v for v in values if not is_number(v)]
    if not other or len(other) == len(values):
        return None
    shown = ", ".join(sorted({"missing" if v is None else repr(v) for v in other})[:3])
    column = ref.rpartition(".")[2]  # by its name: a reference to a list can't stand in the text of an answer
    return f"{len(other)} of the {len(values)} values of {column} are no figures ({shown}) and are left out"


def _column_unit(found: Resolved) -> str | None:
    """The one unit of a held column. Its rows may each say their own."""
    *above, column = found.path or [""]
    rows = [i for i, v in enumerate(found.value) if is_number(v)] if isinstance(column, str) and column else []
    each = dict.fromkeys(unit_of(found.result, [*above, i, column]) for i in rows)
    if len(each) > 1:
        raise ExpressionError(f"the values in {{{found.ref}}} are in different units ({', '.join(map(str, each))})",
                              fix="query the list first and keep the rows of one unit")
    return next(iter(each), None) or found.unit


def bind_references(expression: str, ctx: Any) -> tuple[str, dict[str, Quantity], dict[str, Any], list[str]]:
    """The expression with each `{ref}` replaced by a name; the names' values and units; the inputs as cited; and
    the caveats of the results cited."""
    names: dict[str, Quantity] = {}
    inputs: dict[str, Any] = {}
    caveats: list[str] = []
    problems: list[str] = []

    def bind(match: Any) -> str:
        ref = match.group(1).strip()
        found = resolve(ref, ctx.results)
        if found is None:
            problems.append(unresolved_reason(ref, ctx.results))
            return "_missing"
        name = f"v{len(names)}"
        if found.is_list:
            names[name] = Quantity(list(found.value), _column_unit(found))
            if not is_whole(found):
                caveats.append(f"{{{ref}}} is cut: this covers only the rows held")
            if gap := _left_out(ref, found.value):
                caveats.append(gap)
        elif (said := in_text(found.value)) is not None:
            names[name] = said
        elif found.is_figure:
            names[name] = Quantity(found.value, found.unit)
        else:
            problems.append(f"{{{ref}}} is not a figure (it is {type(found.value).__name__})")
            return "_missing"
        inputs[ref] = found.value if not found.is_list else f"list of {len(found.value)}"
        caveats.extend(c for c in found.result.caveats if c not in caveats)
        return name

    bound = BRACED.sub(bind, expression)
    if problems:
        raise ExpressionError("; ".join(problems), fix="cite held figures by reference in braces")
    return bound, names, inputs, caveats


def _this_moment(ctx: RunContext) -> dict[str, Quantity]:
    return {"today": Quantity(today(ctx).isoformat(), "date"),
            "now": Quantity(datetime.now(zone(ctx)), "datetime")}


@register_tool("calculate")
def calculate_tool(constants: tuple[float, ...] | list[float] = DEFAULT_CONSTANTS) -> BaseTool:
    async def calculate(expression: str, runtime: Runtime, label: str | None = None, unit: str | None = None,
                        quoted_from: Quoted = None) -> tuple[str, dict[str, Any]]:
        """Arithmetic over held figures, cited by reference: `({p2.total} - {p1.total}) / {p1.total} * 100`.
        Type no figure of your own: only constants such as 100, a number the person wrote, or one that stands in a
        passage you read, which you name in `quoted_from`: `{q1.rows[0].spent} - 750`, quoted_from
        `{f1.passages[1].text}`. Units are checked. A list reference works inside sum(), avg(), min(), max(),
        median(), count(). Times: `{p1.starts}` or clock(20, 30) is a time of day, `clock(21) - 45` is 45 minutes
        earlier, `+ hours(2)` two hours later, `in_hours({p1.ends} - {p1.starts})` how long it takes. `today` and `now`
        are known: `days_between(today, {p1.day})`, `hours_between(now, at({p1.day}, {p1.starts}))`. The result is
        held: cite it as {cN.value}."""
        ctx = current(runtime)
        try:
            allowed = allowed_numbers(ctx, messages_of(runtime), constants, quoted_from)
            bound, names, inputs, caveats = bind_references(expression, ctx)
            outcome = Evaluator(names | _this_moment(ctx), constants=allowed).run(bound)
        except KeystoneError as exc:
            return cannot("Can't compute", exc, ctx, quoted_from)
        if not is_number(outcome.value):
            return refused("Can't compute: the expression must give a number.")
        try:
            given = given_unit(normalize_unit(unit), (q.unit for q in names.values())) if unit else None
        except KeystoneError as exc:
            return cannot("Can't hold the result", exc, ctx, quoted_from)
        if given != outcome.unit and given in A_HOUR and outcome.unit in A_HOUR:
            return refused(f"Can't hold the result: it is worked out in {outcome.unit}, not in {unit}. Write "
                           "in_hours(...) around it for hours, or leave `unit` out.")
        outcome = as_asked(outcome, given)
        chosen = outcome.unit or given
        note = f"held as a plain number: '{unit}' is no unit that code writes, so write the word yourself beside the " \
               "reference" if unit and chosen is None else ""
        result = hold(ctx, {"value": outcome.value}, kind="calculation", source="calculate",
                      args={"expression": expression, "inputs": inputs, "label": label,
                            **({"unit": unit} if unit else {}),
                            **({"quoted_from": quoted_from} if quoted_from else {})},
                      units={"value": chosen} if chosen else {},
                      meanings={"value": label} if label else {}, caveats=caveats, lists={}, derived_from=inputs)
        return view_of(ctx, result, note)

    return own_tool(calculate, holds=True)
