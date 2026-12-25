"""Which tool's data carries a measure, and by which breakdown: an index made from the data dictionary, never written by
hand. Words are read through the glossary ("branch" finds what is kept by store) and with spelling mistakes; every word
asked counts, so a field that shares one common word with the ask isn't offered as the measure."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz, process

from keystone.context.ranking import stem
from keystone.core.pack import Dictionary, Pack, Term
from keystone.core.units import kind_of
from keystone.tools.masters import plain

SPELLING = 85
"""How alike two words are, of 100, to be one word misspelled."""
ENOUGH = 0.7
"""The share of the asked words a field's name or meaning must cover."""
ON_MEANING = 0.9
"""A match on the meaning counts this much of one on the name."""
WHOLE = frozenset({"total", "whole", "overall", "all"})
_NOT_MEASURES = frozenset({"text", "date", "datetime"})


def _words(text: str) -> str:
    return " ".join(map(stem, plain(text).split()))


@dataclass(frozen=True)
class Entry:
    tool: str
    field: str
    meaning: str
    unit: str | None
    by: str | None
    """What one row is about (the list's key), None for a figure of the whole."""
    grain: str
    purpose: str

    @property
    def is_measure(self) -> bool:
        return self.unit is not None and kind_of(self.unit) not in _NOT_MEASURES

    @property
    def name(self) -> str:
        return _words(self.field.rsplit(".", 1)[-1])


def index(dictionary: Dictionary) -> list[Entry]:
    out = []
    for tool, entry in dictionary.tools.items():
        for field, info in entry.fields.items():
            listed = entry.lists.get(field.rsplit(".", 1)[0]) if "." in field else None
            out.append(Entry(tool, field, info.meaning or "", info.unit, listed.key if listed else None,
                             (listed.row or "") if listed else "", entry.purpose or ""))
    return out


class Finder:
    def __init__(self, entries: Iterable[Entry], terms: Iterable[Term] = ()) -> None:
        self.entries = list(entries)
        self.same: dict[str, set[str]] = {}
        for term in terms:
            ways = {_words(w) for w in (term.term, *term.also)}
            for way in ways:
                self.same.setdefault(way, set()).update(ways)
        self.vocabulary = sorted({w for e in self.entries for w in f"{e.name} {_words(e.meaning)}".split()})

    def _parts(self, text: str) -> list[set[str]]:
        """What is asked, in its parts: the longest glossary words in it, each with every way of saying it."""
        asked, out, i = _words(text).split(), [], 0
        while i < len(asked):
            j = next(j for j in range(len(asked), i, -1) if j == i + 1 or " ".join(asked[i:j]) in self.same)
            part = " ".join(asked[i:j])
            out.append({part} | self.same.get(part, set()))
            i = j
        return out

    def _is_by(self, entry: Entry, wanted: Collection[str]) -> bool:
        if set(wanted) & WHOLE:
            return entry.by is None
        words = set(f"{_words(entry.by or '')} {_words(entry.grain)}".split())
        return any(set(way.split()) <= words for way in wanted)

    def find(self, measure: str, by: str | None = None) -> tuple[list[Entry], bool]:
        """The entries that carry `measure`, best first, and whether they are kept `by` what was asked (when none is,
        the measure's other breakdowns come back instead)."""
        parts = self._parts(measure)
        if not parts:
            return [], False
        near = {w: {hit for hit, _, _ in process.extract(w, self.vocabulary, scorer=fuzz.ratio, limit=None,
                                                          score_cutoff=SPELLING)}
                for part in parts for way in part for w in way.split()}

        def covered(text: str) -> float:
            """The share of what was asked that `text` says, each part by the one way of saying it that fits best."""
            has = set(text.split())
            shares = [max(sum(bool(near[w] & has) for w in way.split()) / len(way.split()) for way in part)
                      for part in parts]
            return sum(shares) / len(shares)

        scored = []
        for entry in self.entries:
            score = max(covered(entry.name), ON_MEANING * covered(_words(entry.meaning)) if entry.is_measure else 0.0)
            if score >= ENOUGH:
                scored.append((score, max(fuzz.ratio(way, entry.name) for way in parts[0]), entry))
        scored.sort(key=lambda s: (not s[2].is_measure, -s[0], -s[1]))
        found = [entry for _, _, entry in scored]
        if by is None:
            return found, True
        wanted = {way for part in self._parts(by) for way in part} | {_words(by)}
        kept = [e for e in found if self._is_by(e, wanted)]
        return (kept, True) if kept else (found, False)


def is_measure(pack: Pack | None) -> Callable[[str], bool]:
    """Whether the pack's data has a measure of a name."""
    if pack is None or not pack.dictionary.tools:
        return lambda name: False
    finder = Finder(index(pack.dictionary), pack.glossary.terms)
    return lambda name: any(entry.is_measure for entry in finder.find(name)[0])


def described(entries: Iterable[Entry], own: Collection[str], owners: Mapping[str, list[str]], most: int
              ) -> list[dict[str, Any]]:
    """What the model reads of them. A field of a tool it doesn't have names who to `ask`, each colleague once."""
    out: list[dict[str, Any]] = []
    asked: set[str] = set()
    for e in entries:
        item: dict[str, Any] = {"tool": e.tool, "field": e.field, "meaning": e.meaning, "unit": e.unit,
                                "by": e.by or "the whole"}
        if e.tool not in own:
            who = owners.get(e.tool, [])
            if not who or set(who) <= asked:
                continue
            asked |= set(who)
            item["ask"] = who
        out.append(item)
    return out[:most]
