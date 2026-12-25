"""Text cut into passages short enough to cite."""

from __future__ import annotations

import re

PASSAGE_CHARS = 1200


def passages(text: str, size: int = PASSAGE_CHARS) -> list[str]:
    """`text` in passages of about `size` characters, cut between paragraphs (a longer paragraph stays whole up to
    twice that, then is cut at a word)."""
    out: list[str] = []
    for paragraph in (p.strip() for p in re.split(r"\n+", text)):
        rest = paragraph
        while len(rest) > 2 * size:
            cut = rest.rfind(" ", size // 2, size)
            cut = cut if cut > 0 else size
            out.append(rest[:cut])
            rest = rest[cut:].strip()
        if not rest:
            continue
        if out and len(out[-1]) + len(rest) < size:
            out[-1] += "\n" + rest
        else:
            out.append(rest)
    return out
