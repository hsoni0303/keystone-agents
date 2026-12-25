"""Whether a word that states a multiple is true: "half of that total is {c1.value}", "{p1.a}, twice {p1.b}", "loans
doubled from {p1.a} to {p1.b}". The figures of the same sentence must say so, or one of them with what it was calculated
from. Nothing else held counts: among many figures, one is always half of another."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from itertools import product

from keystone.core.display import figure
from keystone.core.references import BRACED, bare, find_result, resolve, strings
from keystone.core.units import comparable, is_number, split
from keystone.verify.held import Held, HeldFigure
from keystone.verify.multiples import Multiple, multiple
from keystone.verify.numbers import TypedFigure

EXACT, ABOUT, ABOUT_HALF = 0.01, 0.1, 0.2
"""How far from the multiple the figures may be, as a share of it: said plainly, said with "about", and "about half",
which is 40% to 60% here as in a claim."""
_ABOUT = re.compile(r"\b(?:about|around|roughly|approximately|nearly|almost|close to|some|(?:just|slightly|a little) "
                    r"(?:over|under|above|below|more than|less than))\s+(?:the\s+)?$", re.IGNORECASE)
_MORE = re.compile(r"\b(?:over|above|more than)\s+$", re.IGNORECASE)
_LESS = re.compile(r"\b(?:under|below|(?:less|fewer) than)\s+$", re.IGNORECASE)
_OPEN = re.compile(r"\b(?:at least|at most|up to)\s+$", re.IGNORECASE)
_END = re.compile(r"[.!?;](?=\s|$)|\n")
_NOT_THE_WHOLE = re.compile(
    r"[,:()]|\b(?:is|are|was|were|be|comes?|came|makes?|made|equals?|means?|gives?|to)\b", re.IGNORECASE)
_FROM = re.compile(r"\bfrom\s+(?:\w+\s+){0,2}$", re.IGNORECASE)

Bounds = tuple[float, float]


def _figures(refs: Iterable[str], held: Held) -> list[HeldFigure]:
    """The figures some references show."""
    return [HeldFigure(bare(ref), float(found.value), found.unit, "") for ref in refs
            if (found := resolve(ref, held.results)) is not None and is_number(found.value)]


def _made_from(cited: list[HeldFigure], held: Held) -> list[HeldFigure]:
    """The figures that the cited ones were calculated from."""
    results = [found[0] for f in cited if (found := find_result(f.ref, held.results))]
    return _figures([ref for r in results if r.kind == "calculation"
                     for words in strings(r.args) for ref in (*BRACED.findall(words), words)], held)


def _around(factor: float, room: float) -> Bounds:
    return factor * (1 - room) - 1e-9, factor * (1 + room) + 1e-9


def _bounds(factor: float, before: str) -> Bounds | None:
    """Between which multiples the figures must lie, by what stands before the word; None where two figures can't tell
    ("at least half")."""
    if _ABOUT.search(before):
        return _around(factor, ABOUT_HALF if factor == 0.5 else ABOUT)
    if _MORE.search(before):
        return math.nextafter(factor, math.inf), 1.0 if factor < 1 else math.inf
    if _LESS.search(before):
        return 0.0, math.nextafter(factor, 0)
    return None if _OPEN.search(before) else _around(factor, EXACT)


def _says_so(said: Multiple, bounds: Bounds, cited: list[HeldFigure], wholes: list[HeldFigure], *, named: bool) -> bool:
    """Whether a cited figure is that multiple of a whole. A percentage says it alone, where no whole is `named`: "half
    of the visits ({p1.late_share})", "doubled ({c1.growth})"."""
    def within(share: float) -> bool:
        return bounds[0] <= share <= bounds[1]

    if not named and any(split(f.unit)[0] == "percent" and within(f.value / 100 + said.changes) for f in cited):
        return True
    return any(part.ref != whole.ref and whole.value and comparable(part.unit, whole.unit)
               and within(part.value / whole.value) for part, whole in product(cited, wholes))


def _whole(said: Multiple, text: str, typed: TypedFigure, end: int) -> str | None:
    """The reference that a sentence names as what the multiple is of: "half of {p1.total}", "doubled from {p1.a}"."""
    refs = list(BRACED.finditer(text, typed.end, end))
    if said.changes:
        return next((ref.group(1) for ref in refs if _FROM.search(text[typed.end:ref.start()])), None)
    return refs[0].group(1) if refs and not _NOT_THE_WHOLE.search(text[typed.end:refs[0].start()]) else None


def share_refused(typed: TypedFigure, text: str, held: Held) -> str | None:
    """What is wrong with words that state a multiple, and how to put it right; None when they are borne out."""
    said = multiple(typed.text)
    if said is None:
        return "it matches no figure you hold; cite a reference, or calculate it first"
    ends = [m.end() for m in _END.finditer(text)]
    start = max((e for e in ends if e <= typed.start), default=0)
    end = min((e for e in ends if e >= typed.end), default=len(text))
    cited = _figures(BRACED.findall(text[start:end]), held)
    whole = _whole(said, text, typed, end)
    wholes = _figures([whole], held) if whole is not None else [*cited, *_made_from(cited, held)]

    def holds(bounds: Bounds | None) -> bool:
        return bounds is not None and _says_so(said, bounds, cited, wholes, named=whole is not None)

    before = text[start:typed.start]
    if holds(_bounds(said.factor, before)):
        return None
    if not (_ABOUT.search(before) or _MORE.search(before) or _LESS.search(before)) and \
            holds(_bounds(said.factor, "about ")):
        return f"the figures of this sentence make it about that, not exactly: write 'about {typed.text.lower()}'"
    exact = _around(said.factor, EXACT)
    made = next((f for f in held.of_calculations if _says_so(said, exact, [f], cited, named=True)), None)
    if made is not None:
        return "the figures this sentence cites don't say so: cite in it the result that does, " \
               f"{{{made.ref}}} ({figure(made.value, made.unit, held.display)})"
    return "the figures this sentence cites don't say so: cite in it both figures that do, calculate one first " \
           "if you must, or leave it out"
