"""The lines of a PDF page in the order a person reads them.

A PDF holds letters and where they stand, mostly in the order they were written, which is the best there is: it knows
which words belong to a figure and which column goes on. But some files are written line by line across their columns,
or one typeface at a time. So the words are also laid out by where they stand, with columns told apart by the gutter
between them, and the written order counts unless it jumps about on that page."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import groupby, pairwise
from statistics import median
from typing import Any

from keystone.core.errors import require_extra

WORD_GAP, SPACED_WORD_GAP = 0.15, 0.3
"""A gap this wide, in sizes of the type, ends a word: many files hold no spaces. Where they do, only a wider one, or
a heading with its letters set apart would fall into letters."""
HOLDS_SPACES = 0.05
"""The share of blanks among the characters from which a page is taken to hold its spaces."""
COLUMN_GAP = 0.9
"""In sizes of the type, wider than the space between two words."""
COLUMN_WIDTH, COLUMN_LINES, COLUMN_FILLED = 12, 4, 0.7
"""What makes a column of prose and not of a table: lines this wide (in sizes of the type), this many beside those of
the other column, and most of them filled to this share."""
LINE_WORDS, JUMPS = 4, 0.08
"""So many jumps for each line of at least so many words, and the written order is no reading order."""

Word = dict[str, Any]


@dataclass(eq=False)
class Piece:
    """Words in a row, without a gap between them that could be a gutter."""

    words: list[Word]

    def __post_init__(self) -> None:
        self.x0, self.x1 = self.words[0]["x0"], self.words[-1]["x1"]
        self.top, self.bottom = (median(w[side] for w in self.words) for side in ("top", "bottom"))

    @property
    def box(self) -> tuple[float, float]:
        return self.top, self.bottom

    @property
    def width(self) -> float:
        return float(self.x1 - self.x0)


def _level(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """Whether two heights (top, bottom) are in one line. A raised figure does; a letter over several lines doesn't."""
    tall, small = sorted((a[1] - a[0], b[1] - b[0]), reverse=True)
    return bool(min(a[1], b[1]) - max(a[0], b[0]) > small / 2 and tall < 2.5 * small)


def _pieces(words: Sequence[Word]) -> list[Piece]:
    rows: list[list[Word]] = []
    open_rows: list[list[Word]] = []
    widest = max((w["size"] for w in words), default=0) * COLUMN_GAP
    for word in sorted(words, key=lambda w: w["x0"]):
        open_rows = [r for r in open_rows if word["x0"] - r[-1]["x1"] <= widest]
        near = [r for r in open_rows if -word["size"] < word["x0"] - r[-1]["x1"] <= COLUMN_GAP * word["size"]
                and _level((word["top"], word["bottom"]), (r[-1]["top"], r[-1]["bottom"]))]
        if near:
            min(near, key=lambda r: abs(r[-1]["bottom"] - word["bottom"])).append(word)
        else:
            rows.append([word])
            open_rows.append(rows[-1])
    return [Piece(r) for r in rows]


def _filled(pieces: Sequence[Piece]) -> bool:
    """Whether these are lines of prose, which run to the column's edge, and not cells of a table."""
    widths = sorted(p.width for p in pieces)
    return bool(widths) and widths[len(widths) // 2] >= COLUMN_FILLED * widths[int(0.9 * (len(widths) - 1))]


def _gutters(pieces: Sequence[Piece], size: float) -> list[float]:
    """Where columns of prose begin that have another one to their left."""
    wide = [p for p in pieces if p.width >= COLUMN_WIDTH * size]
    starts: dict[int, list[Piece]] = defaultdict(list)
    for piece in wide:
        starts[round(piece.x0 / size)].append(piece)
    found: list[tuple[int, float]] = []
    for group in starts.values():
        edge = min(p.x0 for p in group)
        left = [p for p in wide if p.x1 <= edge]
        beside = [p for p in group if any(p.top < o.bottom and o.top < p.bottom for o in left)]
        if len(beside) >= COLUMN_LINES and _filled(group) and _filled(left):
            found.append((len(beside), edge))
    kept: list[float] = []
    for _, edge in sorted(found, reverse=True):  # an indented line starts no column of its own
        if all(abs(edge - other) >= COLUMN_WIDTH * size for other in kept):
            kept.append(edge)
    return kept


def _columns(pieces: Sequence[Piece], gutters: Sequence[float], size: float) -> list[list[Piece]]:
    """The pieces by column, in the order the columns are read: what runs over a gutter ends those above it."""
    if not gutters or not pieces:
        return [list(pieces)] if pieces else []

    def over(edge: float) -> list[Piece]:
        return [p for p in pieces if p.x0 < edge - size and p.x1 > edge + size]

    edge = min(gutters, key=lambda e: len(over(e)))
    across = over(edge)
    whole = {p for p in pieces if p in across or any(_level(p.box, a.box) for a in across)}
    found: list[list[Piece]] = []
    for alone, band in groupby(sorted(pieces, key=lambda p: p.top), key=whole.__contains__):
        some = list(band)
        if alone:
            found.append(some)
            continue
        found += _columns([p for p in some if p.x0 < edge - size], [e for e in gutters if e < edge], size)
        found += _columns([p for p in some if p.x0 >= edge - size], [e for e in gutters if e > edge], size)
    return found


def _rows(column: Iterable[Piece]) -> list[list[Piece]]:
    """The pieces that stand in one line, from left to right."""
    rows: list[list[Piece]] = []
    for piece in sorted(column, key=lambda p: p.top):
        if rows and any(_level(piece.box, p.box) for p in rows[-1]):
            rows[-1].append(piece)
        else:
            rows.append([piece])
    return [sorted(row, key=lambda p: p.x0) for row in rows]


def _jumps(words: Sequence[Word], pieces: Sequence[Piece], gutters: Sequence[float], size: float) -> float:
    """How often the written order leaves a line in its middle, goes over a gutter without going up, or goes back up in
    a column: for each line. Labels and the marks of a formula are written in any order, so only lines of some words
    count, and no step back over an accent."""
    place = {id(w): (piece, i) for piece in pieces for i, w in enumerate(piece.words)}
    lines = {id(piece) for piece in pieces if len(piece.words) >= LINE_WORDS}
    count = 0
    for before, after in pairwise(words):
        (one, i), (other, k) = place[id(before)], place[id(after)]
        if id(one) not in lines or id(other) not in lines:
            continue
        if one is other:
            count += abs(k - i) >= LINE_WORDS
        elif i != len(one.words) - 1 or k:
            count += 1
        elif any(one.x1 <= edge + size and other.x0 >= edge - size for edge in gutters):
            count += other.top > one.top - 2 * size  # the next column begins further up
        else:
            count += other.top < one.top and other.x0 < one.x1 and one.x0 < other.x1
    return count / max(1, len(lines))


def in_order(words: Sequence[Word]) -> list[list[Word]]:
    """The words by line, as they are read. `words` come as they were written, each with its `size`."""
    if not words:
        return []
    size = median(w["size"] for w in words) or 1  # hidden text can have no size at all
    pieces = _pieces(words)
    gutters = _gutters(pieces, size)
    rows = [row for column in _columns(pieces, gutters, size) for row in _rows(column)]
    if _jumps(words, pieces, gutters, size) >= JUMPS:
        return [[w for piece in row for w in piece.words] for row in rows]
    row_of = {id(w): number for number, row in enumerate(rows) for piece in row for w in piece.words}
    return [list(line) for _, line in groupby(words, key=lambda w: row_of[id(w)])]


def _quarter(char: Word) -> int:
    """How far a character is turned, in quarters against the clock."""
    a, b = char["matrix"][:2]
    return round(math.atan2(b, a) / (math.pi / 2)) % 4


def _upright(char: Word, quarters: int, width: float, height: float) -> Word:
    """The character where it stands once the page is turned so that it is upright."""
    x0, x1, top, bottom = char["x0"], char["x1"], char["top"], char["bottom"]
    x0, x1, top, bottom = ((x0, x1, top, bottom), (height - bottom, height - top, x0, x1),
                           (width - x1, width - x0, height - bottom, height - top),
                           (top, bottom, width - x1, width - x0))[quarters]
    return {**char, "x0": x0, "x1": x1, "top": top, "bottom": bottom, "doctop": top, "upright": True}


def lines_of(page: Any) -> list[list[list[Word]]]:
    """The page's lines, each as its words; first those of the text as most of it stands, then of what is turned
    another way, such as a remark along the margin."""
    extract = require_extra("pdfplumber.utils", "files").extract_words
    ways: dict[int, list[Word]] = defaultdict(list)
    for char in page.chars:
        ways[_quarter(char)].append(char)
    found = []
    for quarters, chars in sorted(ways.items(), key=lambda way: -len(way[1])):
        spaced = sum(c["text"].isspace() for c in chars) >= HOLDS_SPACES * len(chars)
        words = extract([_upright(c, quarters, float(page.width), float(page.height)) for c in chars],
                        use_text_flow=True, return_chars=True,
                        x_tolerance_ratio=SPACED_WORD_GAP if spaced else WORD_GAP)
        found.append(in_order([{**w, "size": w["chars"][0]["size"]} for w in words]))
    return found
