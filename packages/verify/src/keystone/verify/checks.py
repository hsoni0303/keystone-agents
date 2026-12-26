"""The built-in checks. Each returns every issue it finds; the verifier sends them back together in one refusal."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel

from keystone.core.addresses import safe_text
from keystone.core.daynames import is_english
from keystone.core.pack import Dictionary
from keystone.core.reconcile import gaps
from keystone.core.references import (
    BRACED,
    OPENED,
    braced,
    cited_results,
    find_result,
    ref_to,
    resolve,
    source_address,
    unresolved_reason,
)
from keystone.core.render import render
from keystone.core.results import Result, Results
from keystone.core.said import claimed
from keystone.verify.claims import check_claim
from keystone.verify.counting import Counting
from keystone.verify.days import wrong_weekdays
from keystone.verify.figures import (
    figures_twice,
    said_again,
    signs_against,
    typed_in,
    units_beside_references,
)
from keystone.verify.held import LONGEST_NAME, PAGING, walk
from keystone.verify.numbers import CURRENCY
from keystone.verify.protocols import CheckContext, Issue, check
from keystone.verify.schemas import Answer, Figure, Handed, TableRef, column_keys, references_in, text_parts

LONGEST_CITED = 300
"""Characters of a text a reference may put into an answer: a name, a title, an address."""
SHOWN_FIELDS, SHOWN_CHARS = 8, 120
"""Of a row's fields, and of a text, that are said back to the writer."""
_AS_A_NUMBER = re.compile(rf"(?:(?<=[{CURRENCY}])|(?<=\bby )|(?<=\bup )|(?<=\bdown ))\{{(?P<ref>[^{{}}\n]+)\}}"
                          r"|\{(?P<of>[^{}\n]+)\}(?=\s?(?:%|(?:percent|per cent|points?|days?|million|billion)\b))")
"""A reference that stands as a number does: after a currency or "up", before a unit."""
TELLING_CHARS = 40
"""The start of a plan item's text by which it is known again in `not_covered`."""


def _cited(obj: BaseModel, ctx: CheckContext) -> list[Result]:
    return cited_results(references_in(obj), ctx.results)


@check("done")
def done(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """What the answer says it has done, or will do, a tool did: else the person waits for what nobody does. After an
    earlier question of the chat it may be that which is meant, so there it is asked once."""
    issues = []
    did, earlier = ({ctx.does[n] for n in names if n in ctx.does} for names in (ctx.done, ctx.before))
    for path, text in text_parts(obj) if ctx.does else ():
        for sentence, may_be in claimed(text, ctx.pack.words if ctx.pack else None, ctx.asked):
            tools = [name for name, does in ctx.does.items() if does in may_be]
            if tools and not may_be & did:
                issues.append(Issue("done", path, once=bool(may_be & earlier), message=(
                    f"\"{sentence[:LONGEST_CITED]}\": no tool did that for this question: call {' or '.join(tools)} "
                    "now, or don't say it")))
    return issues


@check("references")
def references(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Every reference names something held; figure slots name figures and table slots name lists."""
    issues = []
    for path, text in text_parts(obj):
        for ref, found in {m.group(1): resolve(m.group(1), ctx.results) for m in BRACED.finditer(text)}.items():
            if found is None:
                issues.append(Issue("references", path, unresolved_reason(ref, ctx.results)))
            elif found.is_list:
                issues.append(Issue("references", path, f"{{{ref}}} is a list, not a figure: cite one row's field, "
                                                        "or put the list in `tables`"))
            elif isinstance(found.value, dict) and source_address(found) is None:
                issues.append(Issue("references", path, f"{{{ref}}} is a whole row or group, not a figure: cite one of "
                                                        f"its fields ({', '.join(list(found.value)[:SHOWN_FIELDS])})"))
            elif isinstance(found.value, str) and _is_long(found.value) and source_address(found) is None:
                issues.append(Issue("references", path, f"{{{ref}}} is a whole text, and all of it would stand here: "
                                                        "say in your own words what it says"))
        issues += [Issue("references", path, f"{m.group(0)} is an address, and a number belongs there: give the number "
                                             "as it stands in that text, with its source in brackets: 12 orders "
                                             f"({m.group(0)})") for m in _AS_A_NUMBER.finditer(text)
                   if (found := resolve(m["ref"] or m["of"], ctx.results)) is not None and (
                       source_address(found) is not None or "://" in str(found.value))]
        issues += [Issue("references", path, f"'{{{m['ref']}' is opened with a brace and never closed, and names "
                                             "nothing you hold") for m in OPENED.finditer(text)]
    for path, slot in _slots(obj):
        issues.extend(_slot(slot, path, ctx, want_list=isinstance(slot, TableRef)))
    return issues


def _is_long(text: str) -> bool:
    return len(text) > LONGEST_CITED or "\n" in text.strip()


def _slots(obj: Any, path: str = "") -> Iterator[tuple[str, Figure | TableRef]]:
    """Every slot for a figure or a list, also those in the sections of a longer text, with its place."""
    if isinstance(obj, Figure | TableRef):
        yield path, obj
    elif isinstance(obj, BaseModel):
        for name in type(obj).model_fields:
            yield from _slots(getattr(obj, name), f"{path}.{name}" if path else name)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from _slots(item, f"{path}[{i}]")


def _slot(slot: Figure | TableRef, path: str, ctx: CheckContext, *, want_list: bool) -> list[Issue]:
    found = resolve(slot.ref, ctx.results)
    if found is None:
        return [Issue("references", f"{path}.ref", unresolved_reason(slot.ref, ctx.results))]
    if want_list and not found.is_list:
        return [Issue("references", f"{path}.ref", f"{slot.ref} is not a list; a table needs a list like {{q1.rows}}")]
    if isinstance(slot, TableRef) and slot.columns:
        rows = [r for r in found.value if isinstance(r, dict)]
        _, unknown = column_keys(slot.columns, rows)
        if rows and unknown:
            keys = ", ".join(dict.fromkeys(k for r in rows for k in r))
            return [Issue("references", f"{path}.columns",
                          f"{', '.join(unknown)} is not a column of {slot.ref} (its columns: {keys}). Name those, or "
                          "work the new column out first (query or calculate) and cite that list")]
    if not want_list and source_address(found) is not None:
        return [Issue("references", f"{path}.ref", f"{slot.ref} shows where a text can be read, not what it says: "
                      "leave this out, and give the value in your words as it stands in that text, with its source in "
                      f"brackets: 12 orders ({slot.ref})")]
    # a source's own words ("3.16 kg", its address), or a time or measure held as text ("19:30")
    quoted = isinstance(found.value, str) and (found.result.outside or (
        len(found.value) <= LONGEST_NAME and any(c.isdigit() for c in found.value)))
    if not want_list and not found.is_figure and not quoted:
        what = "a list: cite one row's field here, and a whole list in `tables`" if found.is_list else \
            f"a whole row or group: cite one of its fields ({', '.join(list(found.value)[:SHOWN_FIELDS])})" \
            if isinstance(found.value, dict) else "no number: write what it says in the text, by its reference"
        return [Issue("references", f"{path}.ref", f"{slot.ref} is {what}")]
    return []


def _only_text(results: Results) -> str:
    """The references of the one text that a piece of a phase has read: what it says needs no source named."""
    read = [r for r in results.all() if r.outside]
    if len(read) != 1:
        return ""
    return " ".join(braced(ref_to(read[0].id, path)) for path, node in walk(read[0].value, [])
                    if isinstance(node, str))


@check("figures")
def figures(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """No typed figures (G2) and no units written beside references (code adds them)."""
    held = ctx.held(obj)
    read = _only_text(ctx.results) if isinstance(obj, Handed) else ""
    from_code = {c for r in held.cited for c in r.caveats}
    slots = [*(getattr(obj, "key_figures", None) or []), *(getattr(obj, "figures", None) or [])]
    beside = {s.label: braced(s.ref) for s in slots}  # a figure's label is written beside its ref
    half = any(c.relation == "share_about_half" for c in getattr(obj, "claims", None) or [])
    parts = [(path, text) for path, text in text_parts(obj) if text not in from_code]
    elsewhere = " ".join(text for _, text in parts)
    counting, issues = Counting(held, ctx), []
    for path, text in parts:
        typed = typed_in(text, held, beside.get(text, read), elsewhere=elsewhere)
        counts = list(counting.said_in(text)) if typed else []
        for one, why in typed:
            count = next((c for a, b, c in counts if a <= one.start < b and one.text in c.numbers), None)
            if count is not None:
                issues += [] if count.holds else [Issue("figures", path, count.says)]
            elif not (half and one.text.lower() == "half"):
                issues.append(Issue("figures", path, f"'{one.text}' is typed: {why}"))
        issues += [Issue("figures", path, f"'{written}': {instead}")
                   for written, instead in (*(wrong_weekdays(text, held, ctx.today) if ctx.today else ()),
                                            *(signs_against(text, held) if is_english(ctx.display.locale) else ()))]
        issues += [Issue("figures", path, f"'{written}': {instead}", style=True)
                   for written, instead in (*units_beside_references(text, held), *figures_twice(text, held),
                                          *said_again(text, held))]
    return issues


@check("addresses")
def addresses(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """No web address the run wasn't given (G13). Code takes them out anyway; this lets the model cite its source."""
    if ctx.given is None:
        return []
    return [Issue("addresses", path, f"'{lost[:SHOWN_CHARS]}' isn't an address you were given, or loads something: "
                                     "cite a source by the reference of its url (e.g. {w1.results[0].url}), or leave "
                                     "it out")
            for path, text in text_parts(obj)
            for lost in safe_text(render(text, ctx.results, ctx.display).text, ctx.given)[1]]


@check("caveats")
def caveats(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Every caveat of a cited result is carried (the verifier adds missing ones; this reports what it couldn't)."""
    if not hasattr(obj, "caveats"):
        return []
    said = " ".join(obj.caveats).lower()
    return [Issue("caveats", "caveats", f"{r.id} says '{c}' and the answer doesn't")
            for r in _cited(obj, ctx) for c in r.caveats if c.lower() not in said]


def carry_caveats(obj: BaseModel, ctx: CheckContext) -> list[str]:
    """Add each cited result's caveats the model left out; returns notes."""
    if not hasattr(obj, "caveats"):
        return []
    notes = []
    for result in _cited(obj, ctx):
        for caveat in result.caveats:
            if caveat.lower() not in " ".join(obj.caveats).lower():
                obj.caveats.append(caveat)
                notes.append(f"caveat carried from {result.id}")
    return notes


@check("claims")
def claims(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Every comparison holds over the held results (G7), never over a cut list (G4)."""
    return [Issue("claims", f"claims[{i}]", why) for i, claim in enumerate(getattr(obj, "claims", None) or [])
            if (why := check_claim(claim, ctx.results, ctx.display))]


@check("plan", "answer")
def plan(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Every plan item is covered or listed in `not_covered` (G6)."""
    if not ctx.plan_items or not isinstance(obj, Answer):
        return []
    said = " ".join(obj.not_covered).lower()
    return [Issue("plan", "not_covered", f"plan item {item} ('{text}') is neither answered nor listed in not_covered")
            for item, text in ctx.plan_items.items()
            if item not in ctx.covered_items and item.lower() not in said and text.lower()[:TELLING_CHARS] not in said]


@check("length")
def length(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    if not ctx.max_chars:
        return []
    size = sum(len(text) for _, text in text_parts(obj))
    if size <= ctx.max_chars:
        return []
    return [Issue("length", "", f"{size} characters; keep it under {ctx.max_chars} (move detail to an artifact)",
                  style=True)]


@check("one_load")
def one_load(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Figures compared from one source were read from one load of it (G11)."""
    loads: dict[str, set[Any]] = defaultdict(set)
    for result in _cited(obj, ctx):
        if result.source and result.fresh_at:
            loads[result.source].add(result.fresh_at)
    return [Issue("one_load", "", f"figures from {source} come from {len(stamps)} different loads; read them "
                                  "again together or say so in caveats")
            for source, stamps in loads.items() if len(stamps) > 1]


def _measure(ref: str, results: Results) -> tuple[Result, str] | None:
    """The read a reference points into and the field it cites there, whichever row."""
    found = find_result(ref, results)
    if found is None or not found[0].source or found[0].kind not in ("tool", "query"):
        return None
    return found[0], ".".join(str(k) for k in found[1] if isinstance(k, str))


def _counted_otherwise(ref: str, ctx: CheckContext, dictionary: Dictionary) -> str | None:
    """How a cited figure was read differently from the last answer that gave the same measure of the same subject."""
    if (now := _measure(ref, ctx.results)) is None or not (
            subject := getattr(dictionary.tools.get(now[0].source or ""), "subject", None)):
        return None

    def split(args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        given = {k: v for k, v in args.items() if v is not None and k not in PAGING}
        return ({k: v for k, v in given.items() if k in subject}, {k: v for k, v in given.items() if k not in subject})

    about, counted = split(now[0].args)
    for turn in reversed(ctx.turns):
        for earlier, reads in (turn.get("figures") or {}).items():
            then = _measure(earlier, ctx.results)
            if then is None or then[0].source != now[0].source or then[1] != now[1]:
                continue
            about_then, counted_then = split(then[0].args)
            if about_then != about:
                continue
            differ = sorted(k for k in counted.keys() | counted_then.keys() if counted.get(k) != counted_then.get(k))
            if not differ:
                return None
            sides = (", ".join(f"{k}: {side.get(k, 'not set')}" for k in differ) for side in (counted, counted_then))
            return (f"{{{ref}}} is the measure your answer to Q{turn['n']} (\"{turn['question'][:SHOWN_CHARS]}\") gave "
                    f"as {reads}, read now with {next(sides)} and then with {next(sides)}. They will be read as one "
                    "thing: say what this figure covers and that the earlier one covered something else")
    return None


@check("rescoped", "answer")
def rescoped(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """A figure an earlier answer gave for the same subject, counted another way, is said to be another figure."""
    if ctx.pack is None or not ctx.turns:
        return []
    said: dict[tuple[str | None, str], str] = {}
    for ref in references_in(obj):
        if (read := _measure(ref, ctx.results)) and (why := _counted_otherwise(ref, ctx, ctx.pack.dictionary)):
            said.setdefault((read[0].source, read[1]), why)
    return [Issue("rescoped", "", why, once=True) for why in said.values()]


@check("dates")
def dates(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Cited figures carry when they were measured; code states it (G10), so this only flags results without it."""
    return [Issue("dates", "", f"{r.id} has no measured time; say when the figures are from in caveats")
            for r in _cited(obj, ctx) if r.measured_at is None and r.kind in ("tool", "query")
            and not any("as of" in c.lower() for c in getattr(obj, "caveats", []))]


@check("reconcile")
def reconcile(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """The lists cited add up to the totals the pack says they do, where both are cited (G12)."""
    if ctx.pack is None:
        return []
    cited = _cited(obj, ctx)
    said = " ".join(getattr(obj, "caveats", []))
    return [Issue("reconcile", "caveats", f"the sum of {{{gap.column.ref}}} does not equal {{{gap.total.ref}}}; say "
                                          "which is right, or that they differ, in caveats")
            for parts in cited for gap in gaps(parts, cited, ctx.pack, ctx.results)
            if gap.column.ref not in said and gap.total.ref not in said]
