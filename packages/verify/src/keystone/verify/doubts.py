"""What is doubtful about an answer, in words for the person who reads it.

A check speaks to the model that can correct the answer: it names references and what to write instead. That goes to
the model and into `flags`. Under the answer stands what it means for a reader, and the words it is about."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from keystone.core.display import Display
from keystone.core.render import render
from keystone.core.results import Results
from keystone.core.words import phrase
from keystone.verify.edits import place_of
from keystone.verify.protocols import Issue

MEANS = {
    "figures": phrase("a number or a day here could not be confirmed"),
    "references": phrase("something here could not be filled in from the data"),
    "claims": phrase("a comparison here could not be confirmed"),
    "counts": phrase("how many of a list are so could not be confirmed"),
    "names": phrase("a figure here may belong to something else"),
    "sources": phrase("the source may not say this"),
    "addresses": phrase("an address here came from no source"),
    "caveats": phrase("a remark that came with the data is missing"),
    "plan": phrase("a part of what was asked may be missing"),
    "one_load": phrase("figures from one source were read at different times"),
    "dates": phrase("for some figures it is not known when they were measured"),
    "reconcile": phrase("the parts and their total don't add up"),
    "done": phrase("this may not have been done"),
    "submit": phrase("the answer went through no checks"),
    "shape": phrase("a part of the answer was not well formed and is left out"),
    "limits": phrase("the work ended before there was an answer"),
}
"""By check. One that isn't here, such as one of a project's own, is shown as it says it itself."""
NAMED_BY = ("says", "label", "title")
"""Which field of an entry says in words what the entry is."""
LONGEST_QUOTE = 200


def doubts(issues: Sequence[Issue], obj: BaseModel, results: Results, display: Display) -> list[str]:
    """Each doubt once, with every place it is about."""
    found: dict[str, list[str]] = {}
    for issue in issues:
        if issue.style:
            continue
        means = MEANS.get(issue.check)
        quotes = found.setdefault(display.say(means) if means else _shown(issue.message, results, display), [])
        said = _shown(_words_at(obj, issue.path), results, display) if means else ""
        if said and said not in quotes:
            quotes.append(said)
    return [means + (f": {', '.join(f'“{_short(q)}”' for q in quotes)}" if quotes else "")
            for means, quotes in found.items()]


def _shown(text: str, results: Results, display: Display) -> str:
    return render(text, results, display).text.strip().rstrip(".")


def _short(text: str) -> str:
    return text if len(text) <= LONGEST_QUOTE else text[:LONGEST_QUOTE].rsplit(" ", 1)[0] + " …"


def _words_at(obj: BaseModel, path: str) -> str:
    """The words at a place of the answer, or of the entry it is in."""
    way: list[tuple[str | int, object]] = []
    node: object = obj
    for step in place_of(path) or ():
        if isinstance(step, int):
            node = node[step] if isinstance(node, list) and step < len(node) else None
        else:
            node = getattr(node, step, None)
        way.append((step, node))
    for step, node in reversed(way):
        if isinstance(node, str) and step != "ref":
            return node
        if isinstance(node, BaseModel):
            return next((str(said) for name in NAMED_BY if (said := getattr(node, name, None))), "")
    return ""
