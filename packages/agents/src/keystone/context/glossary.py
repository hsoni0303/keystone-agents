"""Finding the glossary entries a question touches: BM25 over each field group (term, also, means) plus fuzzy
matching of the question's words against terms, fused by reciprocal rank."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Protocol, runtime_checkable

from keystone.context.config import TERMS_TOLD
from keystone.context.ranking import BM25, WORD, fuse, ranked, words
from keystone.core.pack import Term


@runtime_checkable
class GlossarySearch(Protocol):
    def search(self, question: str, top_k: int) -> list[Term]: ...


class GlossaryIndex:
    """The default glossary search."""

    def __init__(self, terms: list[Term], fuzzy_cutoff: float = 0.86) -> None:
        self.terms = terms
        self.fuzzy_cutoff = fuzzy_cutoff
        self.groups = [
            BM25([words(t.term) for t in terms]),
            BM25([words(" ".join(t.also)) for t in terms]),
            BM25([words(t.means) for t in terms]),
        ]
        self.names = [[t.term.lower(), *(a.lower() for a in t.also)] for t in terms]

    def _fuzzy(self, question: str) -> list[float]:
        text = question.lower()
        tokens = WORD.findall(text)
        grams = {" ".join(tokens[i:i + n]) for n in (1, 2, 3) for i in range(len(tokens) - n + 1)}
        scores = []
        for names in self.names:
            best = 0.0
            for name in names:
                if re.search(rf"\b{re.escape(name)}\b", text):
                    best = 1.0
                    break
                best = max([best, *(SequenceMatcher(None, name, g).ratio() for g in grams
                                    if abs(len(g) - len(name)) <= 3)])
            scores.append(best if best >= self.fuzzy_cutoff else 0.0)
        return scores

    def search(self, question: str, top_k: int = TERMS_TOLD["worker"]) -> list[Term]:
        if not self.terms:
            return []
        query = words(question)
        rankings = [g.scores(query) for g in self.groups] + [self._fuzzy(question)]
        return [self.terms[i] for i in fuse(map(ranked, rankings))[:top_k]]


def describe(term: Term) -> str:
    also = f" (also: {', '.join(term.also)})" if term.also else ""
    caution = f" Not to be read as: {term.misread}." if term.misread else ""
    two = " This word has two meanings here; say which reading you took." if term.two_meanings else ""
    return f"- {term.term}{also}: {term.means}{caution}{two}"


def term_index(terms: list[Term]) -> str:
    """The terms only, for the system prompt (meanings come after the question, or through `define`)."""
    return ", ".join(sorted(t.term for t in terms))
