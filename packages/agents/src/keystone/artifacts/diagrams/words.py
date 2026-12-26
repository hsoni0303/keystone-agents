"""Texts in boxes: measured, and broken into lines of about the same length."""

from __future__ import annotations

from dataclasses import dataclass

from keystone.artifacts.fonts import Font, pieces

LEADING = 1.26
WIDEST_WORD = 190.0
"""A longer word is broken: no box is made wider for it."""


@dataclass(frozen=True)
class Words:
    lines: tuple[str, ...]
    size: float
    width: float
    bold: bool = False

    @property
    def height(self) -> float:
        return len(self.lines) * self.size * LEADING


def worded(font: Font, text: str, size: float, wide: float, *, bold: bool = False) -> Words:
    """The text in as few lines as `wide` allows, or a long word needs, and no wider than those lines need."""
    text = "".join(_fitting(font, piece, size, bold) for piece in pieces(text))
    whole = pieces(text)
    longest = max((font.width(word.strip(), size, bold=bold) for word in whole), default=0.0)

    def lines(width: float) -> list[str]:
        return font.lines(text, size, width + 0.01, len(whole) + 1, bold=bold)

    widest = max(wide, longest)
    fewest, low = len(lines(widest)), longest
    while widest - low > 1:
        middle = (low + widest) / 2
        if len(lines(middle)) == fewest:
            widest = middle
        else:
            low = middle
    made = lines(widest)
    return Words(tuple(made), size, max((font.width(line, size, bold=bold) for line in made), default=0.0), bold)


def _fitting(font: Font, piece: str, size: float, bold: bool) -> str:
    space = " " if piece.startswith(" ") else ""
    return space + " ".join(_broken(font, piece.strip(), size, bold))


def _broken(font: Font, word: str, size: float, bold: bool) -> list[str]:
    parts = [""]
    for letter in word:
        if parts[-1] and font.width(parts[-1] + letter + "-", size, bold=bold) > WIDEST_WORD:
            parts.append("")
        parts[-1] += letter
    return [f"{part}-" for part in parts[:-1]] + parts[-1:]
