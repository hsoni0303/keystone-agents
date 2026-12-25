"""What the readers share: lines of cells made into a table, text into passages, and what is left out said."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Sequence
from pathlib import Path
from typing import Any

from keystone.core.plugins import Registry, registry
from keystone.documents.config import ReadLimits
from keystone.documents.model import Document, Passage, Table
from keystone.documents.passages import passages
from keystone.documents.tabular import MAX_COLUMNS, as_rows, is_figure

Reader = Callable[[Path, ReadLimits], Document]
READERS: Registry[Reader] = registry("document_readers")

PICTURE = 0.05
"""The share of a page or slide from which a picture may say something: a mark of the house is smaller."""
HEADER_WITHIN = 20
"""Filled lines looked at for the one that names the columns."""


def filled(line: Sequence[Any]) -> list[Any]:
    return [c for c in line if c not in (None, "")]


def _header(lines: Sequence[Sequence[Any]]) -> int | None:
    """Which line names the columns: the first as wide as the widest of the first ones ("Printed on | 3 May" above a
    table of six columns doesn't), or the line right above it when only its first cell is blank, as over row names.
    None when no line has another under it to name. A row with a remark beside it is wider than its table, so where
    most lines are as wide as one further up, that one is the header."""
    counts = [len(filled(line)) for line in lines[:HEADER_WITHIN]][:len(lines) - 1]
    if not counts or max(counts) < 2:
        return None
    at = counts.index(max(counts))
    usual = counts.index(max(filter(lambda n: n > 1, counts), key=lambda n: (counts.count(n), n)))
    if at - usual > 1 or (at > usual and _has_figures(lines[at]) and not _has_figures(lines[usual])):
        return usual
    above = lines[at - 1] if at else []
    return at - 1 if above and above[0] == "" and counts[at - 1] == counts[at] - 1 >= 1 else at


def _has_figures(line: Sequence[Any]) -> bool:
    return any(is_figure(str(c)) for c in filled(line))


def make_table(lines: Iterable[Sequence[Any]], limits: ReadLimits, *, title: str | None = None, page: int | None = None,
               total: int | None = None) -> Table | None:
    """Lines of cells as a table, with what stands above its header as its title. None when there is no table in them.
    `total`: the filled lines there are, when more than were passed."""
    kept = [["" if c is None else c for c in line] for line in lines if filled(line)]
    start = _header(kept)
    if start is None:
        return None
    above = " ".join(str(c) for line in kept[:start] for c in filled(line))
    data = kept[start + 1:]
    rows, units = as_rows([str(c) for c in kept[start]], data, limits.max_rows)
    named = ": ".join(t for t in (title, above) if t)
    found = len(data) if total is None else total - start - 1
    wide = max((len(line) - next(i for i, c in enumerate(reversed(line)) if c != "") for line in kept[start:]
                if len(line) > MAX_COLUMNS), default=0)
    return Table(title=named or None, page=page, rows=rows, units=units, total=found,
                 columns=wide if wide > MAX_COLUMNS else None)


def laid_out(cells: Sequence[Sequence[tuple[Hashable, str]]]) -> list[list[str]]:
    """The lines of a table whose cells may span columns and rows. Each place comes as (which cell it is, its text). A
    spanning name stands in every place it covers, a figure only in its first, or it would be counted twice; a line
    that is one cell is one cell; a header in several lines, group names over columns, becomes one ("Q1" over "Sold":
    "Q1 Sold")."""
    spanning = [0 < len({cell for cell, _ in row}) < len(row) for row in cells]
    whole = [len({cell for cell, _ in row}) == 1 and len(row) > 1 for row in cells]
    top = next((i for i, one in enumerate(whole) if not one), len(cells))
    end = top
    while end < len(cells) - 1 and spanning[end] and not whole[end]:
        end += 1
    seen: set[Hashable] = set()
    lines: list[list[str]] = []
    for i, row in enumerate(cells):
        line = []
        for cell, text in row:
            line.append("" if cell in seen and (whole[i] or (i > end and is_figure(text))) else text)
            seen.add(cell)
        lines.append(line)
    if end > top:
        columns = zip(*lines[top:end + 1], strict=False)
        lines[top:end + 1] = [[" ".join(dict.fromkeys(filter(None, column))) for column in columns]]
    return lines


def cut(text: str, page: int | None = None, heading: str | None = None) -> list[Passage]:
    return [Passage(text=t, page=page, heading=heading or None) for t in passages(text)]


def first(pages: Sequence[Any], limits: ReadLimits, what: str) -> tuple[Sequence[Any], list[str]]:
    if len(pages) <= limits.max_pages:
        return pages, []
    return pages[:limits.max_pages], [f"only the first {limits.max_pages} of {len(pages)} {what} were read"]


def add(tables: list[Table], table: Table | None, limits: ReadLimits, notes: list[str]) -> None:
    if table is None:
        return
    if len(tables) < limits.max_tables:
        tables.append(table)
    elif (left := f"only the first {limits.max_tables} tables were read") not in notes:
        notes.append(left)


def trimmed(document: Document, limits: ReadLimits) -> Document:
    """The document with no more cells in its tables, taken together, than one file may bring."""
    room = limits.max_cells
    for table in document.tables:
        wide = len(table.rows[0]) if table.rows else 1
        table.rows = table.rows[:max(1, room // wide)]
        room = max(0, room - wide * len(table.rows))
    return document
