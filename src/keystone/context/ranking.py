"""Ranking short texts by the words they share with a question: BM25, and rankings put together by reciprocal rank
(RRF). No extra dependencies."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence

WORD = re.compile(r"[^\W_]+")
UNPARTED = re.compile("[\u3005-\u3007\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff"
                      "\uff66-\uff9f\U00020000-\U0003ffff]+")
"""Writing without a space between its words, or with one only after several: Chinese, Japanese, Korean."""
STOP = frozenset(("a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "how", "i", "in", "is",
                  "it", "its", "of", "on", "or", "our", "show", "that", "the", "this", "to", "was", "we", "what",
                  "when", "where", "which", "who", "why", "with", "you", "your", "me", "my", "all"))
RRF_K = 60
"""How little the first places of a ranking stand out: the value of the paper that made RRF known."""


def unit(vector: Sequence[float]) -> list[float]:
    """A vector of length one, so that a product of two is how alike they are."""
    size = math.sqrt(math.sumprod(vector, vector)) or 1.0
    return [x / size for x in vector]


def split_words(text: str) -> list[str]:
    """A text's words, as they stand. Chinese, Japanese and Korean don't part theirs as others do: of such writing every
    two characters that stand together count as a word, which is what search engines do without a dictionary."""
    if UNPARTED.search(text) is None:
        return WORD.findall(text)
    found: list[str] = []
    for run in WORD.findall(unicodedata.normalize("NFKC", text)):  # there "１０" is a usual way to write 10
        end = 0
        for part in UNPARTED.finditer(run):
            found += [run[end:part.start()], *(part[0][i:i + 2] for i in range(max(1, len(part[0]) - 1)))]
            end = part.end()
        found.append(run[end:])
    return [w for w in found if w]


def words(text: str) -> list[str]:
    return [stem(w) for w in split_words(text.lower()) if w not in STOP]


def stem(word: str) -> str:
    """A word without its ending, so `charges` and `charge` are one."""
    for suffix in ("ies", "es", "s", "ing", "ed"):
        if suffix == "es" and not word.endswith(("ses", "xes", "zes", "ches", "shes")):
            continue
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.2, b: float = 0.75) -> None:
        self.docs = docs
        self.k1, self.b = k1, b
        self.avg = sum(map(len, docs)) / len(docs) if docs else 0.0
        df = Counter(w for d in docs for w in set(d))
        n = len(docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}
        self.tf = [Counter(d) for d in docs]

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for doc, tf in zip(self.docs, self.tf, strict=True):
            score = 0.0
            for w in query:
                if w in tf:
                    f = tf[w]
                    score += self.idf[w] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(doc) /
                                                                              (self.avg or 1)))
            out.append(score)
        return out


def ranked(scores: Sequence[float]) -> list[int]:
    """The places of what scored at all, best first."""
    return sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: -scores[i])


def _level(scores: Sequence[float]) -> list[float]:
    """Scores from 0 to 1, so that two kinds can be added."""
    low, high = min(scores, default=0.0), max(scores, default=0.0)
    return [(s - low) / (high - low) if high > low else 0.0 for s in scores]


def merged(by_words: Sequence[float], by_meaning: Sequence[float], meaning: float) -> list[int]:
    """The places of what scored at all by either, best first; `meaning` is the weight of the second. Levelling gives
    the lowest a 0, so it says what comes first and never what was found: one text alone would not be."""
    both = [meaning * m + (1 - meaning) * w for m, w in zip(_level(by_meaning), _level(by_words), strict=True)]
    return sorted((i for i in range(len(both)) if by_words[i] > 0 or by_meaning[i] > 0), key=lambda i: -both[i])


def fuse(rankings: Iterable[Sequence[int]]) -> list[int]:
    """Several rankings as one, best first: each adds 1 / (k + rank) to what it holds."""
    total: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking):
            total[i] = total.get(i, 0.0) + 1.0 / (RRF_K + rank + 1)
    return sorted(total, key=lambda i: (-total[i], i))
