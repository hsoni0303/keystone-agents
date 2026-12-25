"""`define` (glossary meanings) and `find_measure` (which tool and field carries a measure, from the data
dictionary; fields another member owns are marked so the lead asks that member)."""

from __future__ import annotations

import json

from langchain_core.tools import BaseTool

from keystone.context.glossary import GlossaryIndex, describe
from keystone.core.pack import Term
from keystone.core.run import RunContext, current
from keystone.core.state import MEANINGS
from keystone.core.tooling import Runtime, own_tool
from keystone.tools.measures import Finder, described, index
from keystone.tools.meta import register_tool


def _terms(ctx: RunContext) -> list[Term]:
    own: list[Term] = list(ctx.service(MEANINGS) or [])
    return own + (list(ctx.pack.glossary.terms) if ctx.pack else [])


@register_tool("define")
def define_tool(top_k: int = 3) -> BaseTool:
    async def define(term: str, runtime: Runtime) -> str:
        """What a word means here: the glossary's meaning, other names for it, and common misreadings."""
        ctx = current(runtime)
        terms = _terms(ctx)
        hits = GlossaryIndex(terms).search(term, top_k)
        if not hits:
            return f"No set meaning for '{term}'. Use its plain meaning and say so, or ask the person."
        return "\n".join(describe(t) for t in hits)

    return own_tool(define)


@register_tool("find_measure")
def find_measure_tool(most: int = 8) -> BaseTool:
    async def find_measure(measure: str, runtime: Runtime, by: str | None = None) -> str:
        """Which tool and field carries a measure, from the data dictionary. Give the measure in the person's words, and
        `by` for the breakdown wanted: "store", "month", or "total" for the whole. A match with `ask` is a colleague's:
        ask them for it, don't work it out again from your own rows."""
        ctx = current(runtime)
        pack = ctx.pack
        if pack is None or not pack.dictionary.tools:
            return "No data dictionary is loaded; look at your tools' descriptions instead."
        spec, who_has = ctx.service("spec"), ctx.service("tool_owners")
        owners: dict[str, list[str]] = who_has(ctx.service("entry")) if who_has is not None else {}
        own = {t for t, who in owners.items() if spec.name in who} if owners else set(pack.dictionary.tools)
        found, as_asked = Finder(index(pack.dictionary), _terms(ctx)).find(measure, by)
        matches = described(found, own, owners, most)
        if not matches:
            return f"Nothing in the dictionary carries '{measure}'."
        note = {} if as_asked else {"note": f"nothing keeps it by {by}; these are its other breakdowns"}
        return json.dumps({**note, "matches": matches}, ensure_ascii=False)

    return own_tool(find_measure)
