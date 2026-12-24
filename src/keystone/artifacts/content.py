"""What reports and slides are filled with, before either is laid out: texts with their figures in, lists as tables,
charts and diagrams planned, and one font for all of it."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from pydantic import Field

from keystone.artifacts.diagrams.diagram import Diagram
from keystone.artifacts.drawing import Drawn, texts
from keystone.artifacts.fonts import Font, font_for
from keystone.artifacts.kinds import ArtifactSpec, WordedSpec
from keystone.artifacts.material import ROWS_SHOWN, Grid, Material
from keystone.core.errors import KeystoneError
from keystone.core.references import resolve
from keystone.core.words import phrase
from keystone.verify.schemas import Figure, Name, Ref, references_in

MOST_TILES = 4
LONGEST_CELL = 240
TO_KNOW, SOURCES, PAGE_NUMBER = phrase("What to know about the data"), phrase("Sources: {}"), phrase("Page {}")
"""What code writes around a report by itself."""
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class TableSpec(ArtifactSpec):
    """A held list as a table on the page. Rows are filled in by code."""

    ref: Ref = Field(description="the held list, e.g. {q1.rows}")
    title: str | None = Field(None, description="what the rows are, figures as references")
    columns: list[Name] | None = Field(None, description="the list's own columns to show, in order")
    sort: Name | None = Field(None, description="column to order by; '-' before it: from the most")
    top: int | None = Field(None, ge=1, description="only this many rows, after sorting")

    def grid(self, material: Material) -> Grid:
        return material.grid(self.ref, self.columns, sort=self.sort, top=self.top)

    def faults(self, material: Material, rows: int, columns: int) -> Iterator[str]:
        """What keeps it from a page that has room for so many rows and columns."""
        try:
            grid = self.grid(material)
        except KeystoneError as exc:
            yield exc.advice
            return
        if len(grid.columns) > columns:
            yield f"{len(grid.columns)} columns do not fit: choose up to {columns} in `columns`"
        if len(grid.rows) > rows:
            yield (f"{len(grid.rows)} rows are too many here: set `top` to {rows} or fewer, with `sort`; a workbook "
                   "or an export has room for all")


class DocumentSpec(WordedSpec):
    """What every document has."""

    title: str = Field(description="the title, figures as references")


@dataclass
class TableContent:
    title: str | None
    grid: Grid
    remark: str | None = None


@dataclass
class Content:
    """One section or slide, filled."""

    heading: str
    paragraphs: list[str] = field(default_factory=list)
    figures: list[tuple[str, str]] = field(default_factory=list)
    """Each figure as shown, and its label."""
    pictures: list[Drawn] = field(default_factory=list)
    """Charts and diagrams."""
    tables: list[TableContent] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    notes: str = ""

    def texts(self, material: Material) -> Iterator[str]:
        yield from (self.heading, self.notes, *self.paragraphs, *self.bullets)
        for shown, label in self.figures:
            yield from (shown, label)
        for picture in self.pictures:
            yield from texts(picture, material.theme, material.number)
        for table in self.tables:
            yield from (table.title or "", table.remark or "", *(c.label for c in table.grid.columns))
            for row in table.grid.shown:
                yield from row


@dataclass
class Filled:
    """A document ready to be laid out."""

    title: str
    parts: list[Content]
    caveats: list[str]
    sources: list[str]
    font: Font
    notes: list[str]

    def record(self) -> dict[str, int]:
        pictures = [picture for part in self.parts for picture in part.pictures]
        diagrams = sum(isinstance(picture, Diagram) for picture in pictures)
        return {"charts": len(pictures) - diagrams, "diagrams": diagrams,
                "tables": sum(len(p.tables) for p in self.parts)}


def figures(material: Material, wanted: Sequence[Figure]) -> list[tuple[str, str]]:
    return [(material.text(f.ref), material.text(f.label)) for f in wanted]


def table(material: Material, spec: TableSpec) -> TableContent:
    grid = spec.grid(material)
    grid.shown = [[text if len(text) <= LONGEST_CELL else text[:LONGEST_CELL].rstrip() + "…" for text in row]
                  for row in grid.shown]
    remark = material.say(ROWS_SHOWN, some=len(grid.rows), all=grid.total) if len(grid.rows) < grid.total else None
    return TableContent(material.text(spec.title) if spec.title else None, grid, remark)


def filled(spec: DocumentSpec, parts: list[Content], material: Material, *more: str) -> Filled:
    """The parts with what goes around them: title, caveats, sources, and a font that can write it all."""
    title, caveats = material.text(spec.title), [material.text(c) for c in spec.caveats]
    named = [ref for ref in references_in(spec) if resolve(ref, material.results)]
    sources = material.source_lines(named)
    brand = material.brand
    around = [material.say(words) for words in (TO_KNOW, SOURCES, PAGE_NUMBER)]
    font, note = font_for([title, *caveats, *sources, *around, *more, brand.name or "", brand.footer or "",
                           "•…–0123456789", *(t for p in parts for t in p.texts(material))], material.theme)
    return Filled(title, parts, caveats, sources, font, [note] if note else [])


def clean(text: str) -> str:
    """Text without characters an Office file can't hold."""
    return _CONTROL.sub("", text)


def brand_mark(material: Material) -> bytes | None:
    if not material.brand.mark:
        return None
    try:
        with open(material.brand.mark, "rb") as file:
            return file.read()
    except OSError as exc:
        raise KeystoneError(f"the mark {material.brand.mark} can't be read", fix="see artifacts.brand.mark") from exc


def column_widths(content: TableContent, font: Font, width: float, size: float, padding: float) -> list[float]:
    """Widths from what is in the columns: a number or date is never broken, a heading takes one line where there is
    room, short text keeps its room, and long text shares what is left."""
    labels = [font.width(column.label, size, bold=True) for column in content.grid.columns]
    whole = [max([label, *(font.width(row[n], size) for row in content.grid.shown)]) + padding
             for n, label in enumerate(labels)]
    if sum(whole) <= width:
        return whole
    needs: list[float] = []
    fixed: set[int] = set()
    for n, column in enumerate(content.grid.columns):
        cells = [font.width(row[n], size) for row in content.grid.shown]
        words = [font.width(word, size, bold=True) for word in column.label.split()]
        if column.numeric or column.is_time:
            fixed.add(n)
            needs.append(max([*cells, *words, labels[n] / 2 + size]) + padding)
        else:
            needs.append(whole[n])
    if sum(needs) <= width:
        return needs
    left = width - sum(needs[n] for n in fixed)
    text = sorted((n for n in range(len(needs)) if n not in fixed), key=lambda n: needs[n])
    if left < len(text) * (padding + size * 3):
        return [need * width / sum(needs) for need in needs]
    widths = list(needs)
    for at, n in enumerate(text):
        widths[n] = min(needs[n], left / (len(text) - at))
        left -= widths[n]
    return widths
