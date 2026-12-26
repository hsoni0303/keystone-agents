"""Whose figure it is. A cited figure is always one that is held, but a sentence can still give it to the wrong thing:
"lowest at Riverside {p1.rows[3].fines}", where row 3 is Hill Road's. Each row says what it is of, so code can tell."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from keystone.core.references import BRACED, resolve
from keystone.core.results import Results
from keystone.core.units import is_number
from keystone.verify.claims import place_of
from keystone.verify.protocols import CheckContext, Issue, check
from keystone.verify.schemas import Figure, text_parts

Names = dict[tuple[str, ...], str]
"""Names by their words, as they are looked for."""
MOST_WORDS = 6
"""Words of a name that is looked for in a sentence."""
NO_NAMES = frozenset({"other", "others", "total", "all", "none", "unknown", "yes", "no", "open", "closed", "new"})
"""Words a row may be called that a sentence also uses for something else."""
_WORD = re.compile(r"\w+(?:[’'&.-]\w+)*")
_DATE = re.compile(r"\d{4}-\d{2}")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")
_PART_END = re.compile(r"[,;:()–—]")


def _words(text: str) -> tuple[str, ...]:
    return tuple(re.sub(r"[’']s?$", "", w.lower()) for w in _WORD.findall(text))


def _is_name(value: Any) -> bool:
    return isinstance(value, str) and bool(words := _words(value)) and len(words) <= MOST_WORDS \
        and not _DATE.match(value) and "://" not in value


def _names_of(rows: Any) -> dict[str, Names]:
    """What the rows of a list are called, by column."""
    names: dict[str, Names] = {}
    if not isinstance(rows, list) or len(rows) < 2 or not all(isinstance(r, dict) for r in rows):
        return names
    for column in rows[0]:
        values = [r.get(column) for r in rows]
        if all(v is None or _is_name(v) for v in values) and len(set(values)) > 1:
            names[column] = {_words(v): v for v in values if v and _words(v)[0] not in NO_NAMES}
    return names


def _tells_apart(rows: list[dict[str, Any]], column: str, name: str) -> bool:
    """Whether a name is one row's: alone, or for each date of several rows (a month's loans by kind). One that rows
    share, a show with many evenings or a state such as "paid", says less."""
    if sum(r.get(column) == name for r in rows) == 1:
        return True
    dates = [k for k, v in rows[0].items() if isinstance(v, str) and _DATE.match(v)]
    called = [tuple(r.get(d) for d in dates) for r in rows if r.get(column) == name]
    return len({tuple(r.get(d) for d in dates) for r in rows}) < len(rows) and len(set(called)) == len(called)


def _named(words: tuple[str, ...], names: Names) -> tuple[set[str], list[str]]:
    """The names said in these words, the longest first where one holds another, and the words that are left."""
    said, left, at = set(), [], 0
    while at < len(words):
        for size in range(min(MOST_WORDS, len(words) - at), 0, -1):
            if (name := names.get(words[at:at + size])) is not None:
                said.add(name)
                at += size
                break
        else:
            left.append(words[at])
            at += 1
    return said, left


def _is_said(own: str, said: set[str], left: list[str]) -> bool:
    """Whether a row's own name is there, if only in part ("the harbour" for "Harbour branch")."""
    return own in said or any(len(w) > 3 and any(x.startswith(w[:-1]) for x in left) for w in _words(own))


def sentences(text: str) -> Iterator[tuple[int, str]]:
    start = 0
    for end in _SENTENCE_END.finditer(text):
        yield start, text[start:end.start()]
        start = end.end()
    yield start, text[start:]


class _Rows:
    """The names of the lists a text cites, each read once."""

    def __init__(self, results: Results) -> None:
        self.results = results
        self._names: dict[str, dict[str, Names]] = {}

    def names(self, over: str) -> dict[str, Names]:
        if over not in self._names:
            found = resolve(over, self.results)
            self._names[over] = _names_of(found.value if found else None)
        return self._names[over]

    def wrong(self, sentence: str) -> Iterator[tuple[str, str, str, str]]:
        """Each figure that stands with another row's name: its reference, its own name, the other, its row."""
        shown = sentence
        for match in reversed(list(BRACED.finditer(sentence))):  # a name cited by reference is a name said
            value = resolve(match.group(1), self.results)
            if value is not None and isinstance(value.value, str):
                shown = shown[:match.start()] + value.value + shown[match.end():]
        cited = [(match, value, place) for match in BRACED.finditer(shown)
                 if (value := resolve(match.group(1), self.results)) is not None and is_number(value.value)
                 and (place := place_of(value)) is not None]
        whole = BRACED.sub(" ", shown)
        said = [self._said(place, value.value, whole) for _, value, place in cited]
        for i, (match, value, place) in enumerate(cited):
            near = self._said(place, value.value, _around(shown, match))
            if not near.own and not near.telling():  # the nearest words that name a row decide
                near = said[i]
                near.others -= {name for k, other in enumerate(said) if k != i for name in other.own}
            if (other := near.wrong()) is not None:
                yield value.ref, *other, f"{place[0]}[{place[1]}]"

    def _said(self, place: tuple[str, int, str], figure: float, words: str) -> _Said:
        """The names these words say, beside a figure of this row."""
        over, row, field = place
        rows = found.value if (found := resolve(over, self.results)) else []
        said = _Said(rows, row)
        found_in = {column: _named(_words(words), names) for column, names in self.names(over).items()}
        taken = {w for there, _ in found_in.values() for name in there for w in _words(name)}
        for column, (there, left) in found_in.items():
            if not (own := rows[row].get(column)):
                continue
            if _is_said(own, there, [w for w in left if w not in taken]):  # "The Mill House" does not say "guest house"
                said.own.add((column, own))
            true = {r.get(column) for r in rows if r.get(field) == figure}  # of them it is true as well
            said.others |= {(column, name) for name in there - true - {own}}
        return said


@dataclass
class _Said:
    """The names said beside a figure, by column: those of its own row, and those of others."""

    rows: list[dict[str, Any]]
    row: int
    own: set[tuple[str, str]] = field(default_factory=set)
    others: set[tuple[str, str]] = field(default_factory=set)

    def telling(self) -> set[tuple[str, str]]:
        """The others' names that are enough to know their row."""
        return {(column, name) for column, name in self.others if _tells_apart(self.rows, column, name)}

    def wrong(self) -> tuple[str, str] | None:
        """The figure's own name and the other it stands with, where the words fit another row better: "The Tempest on
        Friday" is one of its evenings and not the others."""
        said = self.own | self.others
        fits = max((sum(r.get(column) == name for column, name in said) for r in self.rows), default=0)
        others = self.telling() if not self.own else self.others if fits > len(self.own) else set()
        if not others:
            return None
        column, other = min(others, key=lambda one: (one[0] in {c for c, _ in self.own}, one[1]))
        return str(self.rows[self.row][column]), other


def _around(sentence: str, match: re.Match[str]) -> str:
    """The words right beside a figure: up to the next figure, comma or bracket on either side."""
    before = _PART_END.split(BRACED.split(sentence[:match.start()])[-1])[-1]
    after = _PART_END.split(sentence[match.end():].split("{", 1)[0], maxsplit=1)[0]
    return f"{before} {after}"


@check("names")
def names(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """No figure stands with the name of another row of its list."""
    rows = _Rows(ctx.results)
    slots = [(f"{at}[{i}].label", f"{slot.label}: {slot.ref}") for at in ("key_figures", "figures")
             for i, slot in enumerate(getattr(obj, at, None) or []) if isinstance(slot, Figure)]
    texts = [(path, text) for path, text in text_parts(obj) if BRACED.search(text)]
    return [Issue("names", path, f"{{{ref}}} is {own}'s, not {other}'s ({{{row}}} is the row of {own}): cite "
                                 f"{other}'s row, or say that it is {own}'s")
            for path, text in dict.fromkeys([*texts, *slots]) for _, sentence in sentences(text)
            for ref, own, other, row in rows.wrong(sentence)]
