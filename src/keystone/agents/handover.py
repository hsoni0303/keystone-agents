"""What goes to a member with a request: every held result the request refers to, and what it was worked out from.

An agent sees its own results only. A request that says "compare it with {sales1.p1.total}" would leave the member with
a reference it can't cite, query or calculate with, and a figure it may not type; so the results a request names are
held for the member too, under the same reference."""

from __future__ import annotations

from keystone.core.display import figure
from keystone.core.fencing import fence
from keystone.core.references import Resolved, find_all, held_for, list_info, resolve, rests_on
from keystone.core.run import RunContext

SHOWN = 40
"""References that are told with how they read; the others are held as well."""
TEXT_CHARS = 300
ROWS_LOOKED_AT = 20
"""Rows a list's columns are taken from."""


def reads(found: Resolved, ctx: RunContext) -> str:
    if found.is_list:
        info = list_info(found)
        rows = found.value
        columns = list(dict.fromkeys(str(k) for row in rows[:ROWS_LOOKED_AT] if isinstance(row, dict) for k in row))
        whole = f" of {info.total}" if info is not None and not info.complete and info.total else ""
        return f"a list of {len(rows)}{whole}" + (f" ({', '.join(columns)})" if columns else "")
    if isinstance(found.value, dict):
        return f"a group ({', '.join(map(str, found.value))})"
    text = figure(found.value, found.unit, ctx.display)[:TEXT_CHARS]
    return fence(text, found.ref) if found.result.outside and isinstance(found.value, str) else text


def hand_over(ctx: RunContext, child: RunContext, request: str) -> str:
    """Hold for `child` the results `request` refers to. Returns the lines that tell it how each reference reads, and
    which lists stand behind them: a report cites a list's figures, and whoever builds on it needs its rows."""
    named: dict[str, str] = {}
    lists: dict[str, str] = {}
    for ref in find_all(request):
        result, found = held_for(ref, ctx.results), resolve(ref, ctx.results)
        if result is None or found is None:
            continue
        for used in rests_on(result, ctx.results):
            if used.id not in child.results:
                child.results.put(used)
        named[ref] = reads(found, ctx)
        for name in result.value if isinstance(result.value, dict) else ():
            behind = resolve(f"{result.id}.{name}", ctx.results)
            if behind is not None and behind.is_list and behind.value:
                lists[behind.ref] = reads(behind, ctx)
    lines = [f"- {{{ref}}}: {text}" for ref, text in {**named, **lists}.items()]
    if not lines:
        return ""
    more = f"\n- and {len(lines) - SHOWN} more" if len(lines) > SHOWN else ""
    return ("The references above are held for you too: cite them, query them and calculate with them as they stand.\n"
            + "\n".join(lines[:SHOWN]) + more)
