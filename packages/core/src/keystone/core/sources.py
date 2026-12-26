"""Where what a run holds was read, and what of it people outside wrote."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from pydantic import BaseModel

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.references import held_for, resolve, rests_on, source_address
from keystone.core.render import source_words
from keystone.core.results import Result, Results
from keystone.core.run import RunContext


def origins(refs: Iterable[str], results: Results) -> list[Result]:
    """Where what the references name was read from, each once: not the queries and calculations in between."""
    found: dict[str, Result] = {}
    for ref in refs:
        if (named := held_for(ref, results)) is None:
            continue
        behind = rests_on(named, results)
        read = [r for r in behind if not any(o.id != r.id for o in rests_on(r, results))]
        found |= {r.id: r for r in read if r.kind != "calculation"}
    return list(found.values())


class NamedSource(BaseModel):
    """Where an answer has something from, as a person reads it."""

    name: str
    """A page's address, a file's name with its page, who published it, or the tool that read it."""
    read_at: datetime | None = None


def named_sources(refs: Iterable[str], results: Results, display: Display = DEFAULT_DISPLAY) -> list[NamedSource]:
    """What the references of an answer rest on, each once, with the first time it was read."""
    found: dict[str, NamedSource] = {}
    for ref in refs:
        if (named := resolve(ref, results)) is None:
            continue
        address = source_address(named)
        said = source_words(address, display) if address else None
        for read in [named.result] if address else origins([ref], results):
            held = read.value if isinstance(read.value, dict) else {}
            name = said or str(held.get("url") or held.get("file") or read.origin or read.source or read.kind)
            before = found.get(name)
            if before is None or (read.measured_at and before.read_at and read.measured_at < before.read_at):
                found[name] = NamedSource(name=name, read_at=read.measured_at)
    return list(found.values())


def outside_sources(ctx: RunContext, under: str = "") -> list[str]:
    """Where the outside content this run holds came from, whichever agent read it (or those under call `under`): page
    addresses, else tools."""
    run = Results(ctx.store, under)
    found: dict[str, None] = {}
    for rid in run.ids():
        result = run.get(rid)
        if result is not None and result.outside:
            held = result.value if isinstance(result.value, dict) else {}
            url = held.get("url") or (held.get("from") if result.kind == "text" else None)
            found[str(url or result.source or result.kind)] = None
    return list(found)
