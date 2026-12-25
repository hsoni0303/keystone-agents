"""Names and codes against master lists (G6): `resolve` finds the code of each name and never picks between several;
`labels` gives display names for codes. Masters come from the pack (`data_rules.masters`) or from a held list."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool
from rapidfuzz import fuzz, process

from keystone.core.errors import KeystoneError
from keystone.core.holding import fence_outside, hold, refused, view_of
from keystone.core.references import bare, find_result
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, own_tool
from keystone.tools.meta import register_tool
from keystone.tools.rows import key_of, table

MIN_SCORE = 80
"""Of 100, how alike a name must be to be offered."""
MOST = 5
"""Names offered for one that is in no list."""


@dataclass(frozen=True)
class Master:
    """A master list: each code's name, and whether every entry is in it."""

    names: dict[str, str]
    whole: bool = True
    caveats: list[str] = field(default_factory=list)


def masters_of(ctx: RunContext) -> dict[str, dict[str, str]]:
    return ctx.pack.data_rules.masters if ctx.pack is not None else {}


def master(name: str, ctx: RunContext, code: str = "code", label: str = "name") -> Master:
    """A master list, from the pack by name or from a held list by reference."""
    known = masters_of(ctx)
    name = bare(name)
    if name in known:
        return Master(dict(known[name]))
    if find_result(name, ctx.results) is None:
        raise KeystoneError(f"no master list '{name}'",
                            fix=f"use one of: {', '.join(sorted(known)) or 'none in the pack'}, or a held list "
                                "reference such as {p1.rows}")
    data = table(name, ctx.results)
    data.check([code, label])
    names = {key: str(row.get(label) if row.get(label) is not None else key) for row in data.rows
             if (key := key_of(row.get(code))) is not None}
    return Master(names, data.whole and not data.left_out, data.caveats)


def plain(text: str) -> str:
    """A name without case, punctuation or extra space: how two spellings of one name are compared."""
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def match_name(name: str, names: dict[str, str]) -> dict[str, Any]:
    """The code of `name`: `exact` when one entry has it as its name or code, `several` or `close` with the
    candidates, or `none`."""
    wanted = plain(name)
    by_name: dict[str, list[str]] = defaultdict(list)
    for code, label in names.items():
        by_name[plain(label)].append(code)
    exact = by_name.get(wanted) or [c for c in names if plain(c) == wanted]
    if wanted and len(exact) == 1:
        return {"name": name, "match": "exact", "code": exact[0], "label": names[exact[0]]}
    if wanted and exact:
        return {"name": name, "match": "several", "candidates": [{"code": c, "label": names[c]} for c in exact]}
    choices = {code: plain(label) for code, label in names.items()}
    close = process.extract(wanted, choices, scorer=fuzz.WRatio, limit=MOST, score_cutoff=MIN_SCORE) if wanted else []
    if not close:
        return {"name": name, "match": "none"}
    return {"name": name, "match": "close", "candidates": [{"code": code, "label": names[code]} for _, _, code in
                                                            close]}


def _to_do(found: list[dict[str, Any]], where: Master) -> str:
    open_ = [f["name"] for f in found if f["match"] in ("several", "close")]
    none = [f["name"] for f in found if f["match"] == "none"]
    said = []
    if open_:
        said.append(f"{', '.join(open_)}: no single exact match; take one only where the question or the data says "
                    "which, and say so, else ask the person")
    if none:
        said.append(f"{', '.join(none)}: " + ("not in this list, nor anything close: say that it isn't there"
                                              if where.whole else "not among the rows held, and the list is cut: "
                                                                  "it may still exist"))
    return "; ".join(said)


@register_tool("resolve")
def resolve_tool() -> BaseTool:
    async def resolve(names: list[str], master_list: str, runtime: Runtime, code_column: str = "code",
                      name_column: str = "name") -> tuple[str, dict[str, Any]]:
        """Find the codes of names in a master list: one of the pack's by its name, or a held list by its reference
        (with its code_column and name_column). Give every name at once, as the person wrote it. One exact match gives
        its code; several or only close ones come back as candidates: the tool never picks one."""
        ctx = current(runtime)
        try:
            entries = master(master_list, ctx, code_column, name_column)
        except KeystoneError as exc:
            return refused(exc.advice)
        found = [match_name(n, entries.names) for n in names]
        result = hold(ctx, {"names": found}, kind="resolve", source="resolve", lists={}, caveats=entries.caveats,
                      args={"names": names, "master_list": master_list, "code_column": code_column,
                            "name_column": name_column}, derived_from=[master_list])
        return view_of(ctx, result, note=_to_do(found, entries))

    return own_tool(resolve, holds=True)


@register_tool("labels")
def labels_tool() -> BaseTool:
    async def labels(codes: list[str], master_list: str, runtime: Runtime, code_column: str = "code",
                     name_column: str = "name") -> str:
        """Display names for codes from a master list. A code the list doesn't have comes back as null."""
        ctx = current(runtime)
        try:
            entries = master(master_list, ctx, code_column, name_column)
        except KeystoneError as exc:
            return exc.advice
        found = json.dumps({c: entries.names.get(str(c).strip()) for c in codes}, ensure_ascii=False)
        source = find_result(master_list, ctx.results)
        return fence_outside(found, source[0]) if source else found

    return own_tool(labels)
