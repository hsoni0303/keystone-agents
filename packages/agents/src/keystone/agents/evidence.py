"""What a research has found: statements, each with the place in a source where it stands."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from keystone.agents.sources import Place, place_of
from keystone.context.ranking import words
from keystone.core.references import find_all, resolve
from keystone.core.render import render
from keystone.core.run import RunContext

SAME_TEXT = 0.7
"""The share of five-word stretches from which two passages count as one text."""


@dataclass(frozen=True)
class Due:
    """Something to find out, and the question of the brief it belongs to."""

    question: str
    asks: str
    searches: tuple[str, ...] = ()


@dataclass
class Evidence:
    question: str
    says: str
    """The statement, with its reference as the agent can cite it."""
    reads: str
    place: Place
    words: str = ""
    """The words of the source that make it, where they were copied out."""


@dataclass
class Found:
    """What came of a round."""

    evidence: list[Evidence] = field(default_factory=list)
    missing: list[tuple[str, str]] = field(default_factory=list)
    """What was not found, or why nothing came of a question."""
    doubted: int = 0
    """Statements left out, as the source they cite doesn't make them."""


@dataclass
class Ledger(Found):
    """All that was found so far. The same text at another address is no second source."""

    also: dict[str, list[str]] = field(default_factory=dict)
    """The other addresses of a text, by the one it was read at."""

    def take(self, found: Found) -> None:
        self.evidence += found.evidence
        self.missing += found.missing
        self.doubted += found.doubted

    def sources(self) -> int:
        """Addresses with a text of their own."""
        own: dict[str, list[str]] = {}
        for one in self.evidence:
            place = str(one.place.address)
            if place not in own and not any(same_text(one.place.said, said) for texts in own.values()
                                            for said in texts):
                own[place] = []
            if place in own:
                own[place].append(one.place.said)
        return len(own)

    def _elsewhere(self, place: Place) -> list[str]:
        """Where else the same text stands."""
        others = [str(e.place.address) for e in self.evidence
                  if e.place.address != place.address and same_text(e.place.said, place.said)]
        return list(dict.fromkeys([*self.also.get(place.address or "", []), *others]))

    def lines(self) -> Iterator[str]:
        """Each as a model reads it, by its number."""
        for number, one in enumerate(self.evidence, 1):
            place = one.place
            also = ", ".join(self._elsewhere(place))
            about = [place.address, place.about.get("published"), place.about.get("read"),
                     f"the same text at {also}" if also else None]
            yield f"{number}. ({one.question}) {one.reads} [{', '.join(filter(None, about))}]"

    def rows(self, order: Iterable[str]) -> list[dict[str, Any]]:
        """Each as the agent is given it, question by question."""
        at = {question: i for i, question in enumerate(order)}
        rows = [{"n": str(n), "question": e.question, "says": e.says, **({"words": e.words} if e.words else {}),
                 "source": e.place.address,
                 **{k: e.place.about[k] for k in ("title", "published", "read") if k in e.place.about},
                 **({"same_text_at": also} if (also := self._elsewhere(e.place)) else {})}
                for n, e in enumerate(self.evidence, 1)]
        return sorted(rows, key=lambda row: at[str(row["question"])])


def evidence_of(question: str, says: str, ctx: RunContext, words: str = "") -> Evidence | None:
    """A statement as evidence, if it cites something from outside."""
    reads = render(says, ctx.results, ctx.display).text
    for ref in find_all(says):
        found = resolve(ref, ctx.results)
        if found is not None and found.result.outside and (place := place_of(found, reads)).said:
            return Evidence(question, says, reads, place, words)
    return None


def same_text(one: str, other: str) -> bool:
    """Whether two passages are one text, as when a site takes over what another wrote."""
    a, b = (_stretches(text) for text in (one, other))
    return bool(a and b) and len(a & b) >= SAME_TEXT * min(len(a), len(b))


@lru_cache(maxsize=512)
def _stretches(text: str) -> frozenset[int]:
    """Taken apart once: each passage is compared with every other, again and again."""
    said = words(text)
    return frozenset(hash(tuple(said[i:i + 5])) for i in range(len(said) - 4))
