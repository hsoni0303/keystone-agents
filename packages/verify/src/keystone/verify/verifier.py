"""The verify step (G5): fix what code can fix (link typed figures, carry caveats), run every enabled check, and
return all problems together so one refusal lists them all."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from pydantic import BaseModel

from keystone.core.references import cited_results, resolve, rests_on
from keystone.core.results import Results
from keystone.core.specparts import CheckMode
from keystone.verify import checks as _checks  # noqa: F401  (these four register the built-in checks)
from keystone.verify import comparing as _comparing  # noqa: F401
from keystone.verify import counting as _counting  # noqa: F401
from keystone.verify import names as _names  # noqa: F401
from keystone.verify.brackets import without_footnotes
from keystone.verify.checks import carry_caveats
from keystone.verify.figures import closed, link_figures, sourced, without_braces
from keystone.verify.protocols import CHECKS, CheckContext, Issue
from keystone.verify.schemas import references_in, with_texts

log = logging.getLogger("keystone.verify")


@dataclass
class Verdict:
    obj: BaseModel
    refused: list[Issue] = field(default_factory=list)
    logged: list[Issue] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return not self.refused


def _shown_of(obj: BaseModel, results: Results) -> set[str]:
    """The results an answer shows something of, a figure, a text or a table, and what those were worked out from."""
    figures = [ref for ref in references_in(obj) if (found := resolve(ref, results)) is not None
               and not isinstance(found.value, list | dict)]
    tables = [t.ref for t in getattr(obj, "tables", None) or []]
    return {source.id for result in cited_results([*figures, *tables], results)
            for source in rests_on(result, results)}


def _fix(obj: BaseModel, ctx: CheckContext, modes: Mapping[str, CheckMode]) -> tuple[BaseModel, list[str]]:
    notes: list[str] = []
    if modes.get("figures", "off") != "off":
        held = ctx.held(obj)
        from_code = {c for r in held.cited for c in r.caveats}
        shown = _shown_of(obj, ctx.results)

        def linked(text: str) -> str:
            if text in from_code:
                return text
            plain, unbraced = without_braces(sourced(closed(text, ctx.results), ctx.results), held)
            with_links, links = link_figures(plain, held)
            said, footnotes = without_footnotes(with_links, held, shown)
            notes.extend([*unbraced, *links, *footnotes])
            return said

        obj = type(obj).model_validate(with_texts(obj, linked))
    if modes.get("caveats", "off") != "off":
        notes.extend(carry_caveats(obj, ctx))
    return obj, notes


def _fault(verdict: Verdict, name: str) -> None:
    """A check that breaks is our fault, not the writer's: it can't be put right by writing the answer again. The
    answer goes out marked as not checked for this."""
    log.exception("the check '%s' failed", name)
    verdict.logged.append(Issue(name, "", "this could not be checked (a fault in the check itself)"))


def verify(obj: BaseModel, ctx: CheckContext, modes: Mapping[str, CheckMode]) -> Verdict:
    """Run every check that is not off. `send_back` problems refuse; `log` problems are kept as flags."""
    verdict = Verdict(obj=obj)
    try:
        verdict.obj, verdict.notes = _fix(obj, ctx, modes)
    except Exception:
        _fault(verdict, "figures")
    for name, mode in modes.items():
        if mode == "off":
            continue
        found = CHECKS.get(name)
        if ctx.target not in found.applies_to:
            continue
        try:
            issues = found(verdict.obj, ctx)
        except Exception:
            _fault(verdict, name)
            continue
        said = {(i.path, i.message) for i in verdict.refused}  # two checks may find the same
        (verdict.refused if mode == "send_back" else verdict.logged).extend(
            i for i in issues if (i.path, i.message) not in said)
    return verdict
