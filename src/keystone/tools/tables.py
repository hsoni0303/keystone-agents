"""Tools over lists already held (G1-G4): `query` (filter, derive, group, aggregate, rank), `lookup` (key join) and
`make_list` (the answer's table). Rows never pass through the model; every output is held, says what was done, and
knows whether the list it came from was whole."""

from __future__ import annotations

from typing import Any, Literal

from langchain_core.tools import BaseTool

from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, view_of
from keystone.core.pack import calendar_of
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.tools.derived import Derive
from keystone.tools.derived import derive as derive_column
from keystone.tools.joins import join
from keystone.tools.meta import register_tool
from keystone.tools.rows import Aggregate, Order, Table, Where, references_in, table
from keystone.tools.typed import cannot
from keystone.verify.typed import DEFAULT_CONSTANTS, Quoted, allowed_numbers

UNMATCHED = 50
"""Keys held of the rows that a join found no partner for."""


def _asked(**given: Any) -> dict[str, Any]:
    """The arguments a call was made with, without what was left out: the record of what a result is."""
    return {k: [v.model_dump(exclude_none=True) for v in value] if isinstance(value, list) and hasattr(
        value[0], "model_dump") else value for k, value in given.items() if value not in (None, [], {}, False)}


def _hold_rows(ctx: RunContext, data: Table, *, kind: str, tool: str, asked: dict[str, Any], sources: list[str],
               extra: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    rows, units = data.held()
    if (pack := ctx.pack) is not None:
        rows = pack.data_rules.named(rows)
    result = hold(ctx, {"rows": rows, **(extra or {})}, kind=kind, source=tool, args=asked, units=units,
                  lists={"rows": data.info}, caveats=_caveats(data), derived_from=sources)
    return view_of(ctx, result, note="; ".join(data.did))


def _caveats(data: Table) -> list[str]:
    cut = [] if data.whole else [f"built from a cut list ({data.source}); totals and rankings cover only the rows held"]
    return [*data.caveats, *cut]


@register_tool("query")
def query_tool() -> BaseTool:
    async def query(source: str, runtime: Runtime, where: list[Where] | None = None,
                    derive: list[Derive] | None = None, group_by: list[str] | None = None,
                    aggregates: list[Aggregate] | None = None, order_by: list[Order] | None = None,
                    top: int | None = None, quoted_from: Quoted = None) -> tuple[str, dict[str, Any]]:
        """Filter, derive columns, group, aggregate and rank a held list without reading its rows: source is a list
        reference such as {p1.rows}. The output is held as a new result you cite by reference, with a note on what was
        done. A figure typed in a formula must be the person's own, or stand in a passage you name in `quoted_from`."""
        ctx = current(runtime)
        asked = _asked(source=source, derive=derive, where=where, group_by=group_by, aggregates=aggregates,
                       order_by=order_by, top=top, quoted_from=quoted_from)
        sources = [source, *references_in(where or [])]
        try:
            data = table(source, ctx.results)
            typed = allowed_numbers(ctx, messages_of(runtime), DEFAULT_CONSTANTS, quoted_from)
            calendar = calendar_of(ctx.pack)
            for new in derive or []:
                sources += derive_column(data, new, ctx.results, typed, calendar)
            data.where(where or [], ctx.results)
            if aggregates and not group_by:
                figures, units = data.totals(aggregates)
                result = hold(ctx, figures, kind="query", source="query", args=asked, units=units, lists={},
                              caveats=_caveats(data), derived_from=sources)
                return view_of(ctx, result, note="; ".join(data.did))
            if group_by:
                data.group(group_by, aggregates or [])
            data.order(order_by or [], top)
        except KeystoneError as exc:
            return cannot("Can't run the query", exc, ctx)
        return _hold_rows(ctx, data, kind="query", tool="query", asked=asked, sources=sources)

    return own_tool(query, holds=True)


@register_tool("lookup")
def lookup_tool() -> BaseTool:
    async def lookup(left: str, right: str, key: str, runtime: Runtime, right_key: str | None = None,
                     columns: list[str] | None = None, rename: dict[str, str] | None = None,
                     keep: Literal["left", "both"] = "left", absent_as_zero: bool = False
                     ) -> tuple[str, dict[str, Any]]:
        """Join two held lists on a key: each row of `left` gets the matching row of `right` (its `columns`, or all).
        A column both have needs a new name in `rename`, e.g. {"sales": "last_year_sales"}. keep="both" also keeps the
        rows only `right` has; absent_as_zero says that a row a list lacks means none of its figures."""
        ctx = current(runtime)
        asked = _asked(left=left, right=right, key=key, right_key=right_key, columns=columns, rename=rename,
                       keep=keep if keep == "both" else None, absent_as_zero=absent_as_zero)
        try:
            data = table(left, ctx.results)
            missing, extra = join(data, table(right, ctx.results), key, right_key or key, columns=columns,
                                  rename=rename, keep_both=keep == "both", absent_as_zero=absent_as_zero)
        except KeystoneError as exc:
            return cannot("Can't join", exc, ctx)
        if missing and not absent_as_zero:
            data.caveats.append(f"{len(missing)} rows of {left} had no match in {right}")
        return _hold_rows(ctx, data, kind="query", tool="lookup", asked=asked, sources=[left, right],
                          extra={"unmatched": missing[:UNMATCHED],
                                 **({"only_right": extra[:UNMATCHED]} if extra else {})})

    return own_tool(lookup, holds=True)


@register_tool("make_list")
def make_list_tool() -> BaseTool:
    async def make_list(source: str, runtime: Runtime, columns: list[str] | None = None,
                        order_by: list[Order] | None = None, top: int | None = None,
                        title: str | None = None) -> tuple[str, dict[str, Any]]:
        """Make the table for your answer from a held list (pick columns, order, top N) without the rows passing
        through you. Put the new list's reference, e.g. {l1.rows}, in the answer's tables."""
        ctx = current(runtime)
        try:
            data = table(source, ctx.results)
            data.order(order_by or [], top)
            if columns:
                data.pick(columns)
        except KeystoneError as exc:
            return cannot("Can't make the list", exc, ctx)
        return _hold_rows(ctx, data, kind="list", tool="make_list", sources=[source], asked=_asked(
            source=source, columns=columns, order_by=order_by, top=top, title=title))

    return own_tool(make_list, holds=True)
