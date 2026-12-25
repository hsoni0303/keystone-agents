"""Finding a text by the words typed so far: a word is found by its beginning, whatever its case or accents. The same
words are kept beside a text and looked for in it, so every store finds the same."""

from __future__ import annotations

import re
import unicodedata

_MARKS = "".join(chr(c) for c in range(0x300, 0x10000) if unicodedata.category(chr(c)).startswith("M"))
_WORD = re.compile(rf"[^\W_](?:[^\W_]|[{_MARKS}])*")
_ACCENT = re.compile("[\u0300-\u036f]")
LONGEST_WORD, LONGEST_TEXT = 60, 200_000
BEFORE, AFTER = 60, 140


def _plain(word: str) -> str:
    return _ACCENT.sub("", unicodedata.normalize("NFKD", word)).casefold()[:LONGEST_WORD]


def words_in(text: str) -> list[str]:
    """The different words of a text, as they are kept and looked for."""
    return sorted({_plain(word) for word in _WORD.findall(text[:LONGEST_TEXT])})


def has(words: list[str], wanted: list[str]) -> bool:
    """Whether every wanted word begins one of these."""
    return all(any(word.startswith(one) for word in words) for one in wanted)


def shown_in(text: str, wanted: list[str]) -> list[dict[str, str | bool]]:
    """The part of a text around the first word found, in pieces of which some are what was looked for (`hit`). Empty
    when none is in it."""
    line = " ".join(text.split())
    hits = [m.span() for m in _WORD.finditer(line) if _plain(m[0]).startswith(tuple(wanted))]
    if not hits:
        return []
    start = line.rfind(" ", 0, max(hits[0][0] - BEFORE, 0)) + 1
    end = line.find(" ", min(hits[0][1] + AFTER, len(line)))
    end = len(line) if end < 0 else end
    pieces, at = [("…" if start else "", False)], start
    for begins, ends in hits:
        if ends <= end:
            pieces += [(line[at:begins], False), (line[begins:ends], True)]
            at = ends
    pieces.append((line[at:end] + ("…" if end < len(line) else ""), False))
    return [{"text": piece, "hit": hit} for piece, hit in pieces if piece]
