"""PDF files: text by page under the headings their type shows, and ruled tables, also with cells that span columns or
rows. A page that is a picture, and one with a table drawn without rules, are named: a model that sees can read those
from the page's picture (`keystone.documents.pictures`)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keystone.core.errors import require_extra
from keystone.documents.building import PICTURE, READERS, add, cut, first, laid_out, make_table
from keystone.documents.config import ReadLimits
from keystone.documents.model import Document, Passage, Table
from keystone.documents.reading_order import Word, lines_of
from keystone.documents.tabular import is_figure

HEADING_SIZE, HEADING_CHARS = 1.15, 120
"""A line this much larger than the body text, or all bold, and no longer than this is a heading."""
SCAN_CHARS = 40
"""A page with less text than this is a picture, whatever is stamped on it."""
WHOLE_PAGE = 0.9
"""A picture over so much of a page with text is its paper, or a scan whose text is known."""
SAME_PLACE = 3
"""A picture that stands at one place on so many pages belongs to the paper too."""
FIGURE_LINES, LINE_FIGURES = 4, 2
"""So many lines with so many figures outside every ruled table are a table without rules, not prose."""


@dataclass
class _Line:
    text: str
    size: float
    bold: bool


@dataclass
class _Page:
    number: int
    lines: list[_Line] = field(default_factory=list)
    sizes: Counter[float] = field(default_factory=Counter)
    aside: str = ""
    """What is turned another way than the text, as a remark along the margin."""
    pictures: list[tuple[int, ...]] = field(default_factory=list)
    """Where the larger ones stand."""
    scan: bool = False
    unruled: bool = False


def _inside(thing: dict[str, Any], box: tuple[float, float, float, float]) -> bool:
    middle_x, middle_y = (thing["x0"] + thing["x1"]) / 2, (thing["top"] + thing["bottom"]) / 2
    return bool(box[0] <= middle_x <= box[2] and box[1] <= middle_y <= box[3])


def _cells(table: Any) -> list[list[tuple[Any, str]]]:
    """Every place in a ruled table with the cell that covers it: pdfplumber leaves a place blank where a cell spans."""
    texts = {cell: (text or "").strip() for row, said in zip(table.rows, table.extract(), strict=True)
             for cell, text in zip(row.cells, said, strict=True) if cell is not None}
    width = max(len(row.cells) for row in table.rows)
    across = []  # each column by its narrowest cell: one that spans several columns starts in the first of them
    for c in range(width):
        own = [row.cells[c] for row in table.rows if c < len(row.cells) and row.cells[c] is not None]
        across.append(min(own, key=lambda b: b[2] - b[0]) if own else None)
    lines = []
    for r, row in enumerate(table.rows):
        heights = [b for b in row.cells if b is not None]
        middle = min((b[3] - b[1], (b[1] + b[3]) / 2) for b in heights)[1] if heights else 0.0
        line = []
        for c in range(width):
            cell = row.cells[c] if c < len(row.cells) else None
            if cell is None and (column := across[c]) is not None:
                x = (column[0] + column[2]) / 2
                cell = next((b for b in texts if b[0] <= x <= b[2] and b[1] <= middle <= b[3]), None)
            line.append((cell or (r, c), texts.get(cell, "") if cell is not None else ""))
        lines.append(line)
    return lines


def _line(words: list[Word]) -> _Line:
    chars = [c for w in words for c in w["chars"]]
    return _Line(" ".join(w["text"] for w in words), sum(c["size"] for c in chars) / len(chars),
                 all("bold" in str(c.get("fontname", "")).lower() for c in chars))


def _text(page: Any, boxes: list[Any], known: _Page) -> None:
    kept = page.filter(lambda o: not any(_inside(o, b) for b in boxes)) if boxes else page
    ways = [[_line(words) for words in lines] for lines in lines_of(kept)]
    known.lines = ways[0] if ways else []
    known.aside = "\n".join(line.text for way in ways[1:] for line in way)
    figures = [sum(map(is_figure, line.text.split())) >= LINE_FIGURES for line in known.lines]
    known.unruled = sum(figures) >= FIGURE_LINES


def _pictures(page: Any) -> list[tuple[int, ...]]:
    boxes = [(max(i["x0"], 0), max(i["top"], 0), min(i["x1"], page.width), min(i["bottom"], page.height))
             for i in page.images]
    whole = page.width * page.height
    return [tuple(map(round, b)) for b in boxes if b[2] > b[0] and b[3] > b[1]
            and PICTURE <= (b[2] - b[0]) * (b[3] - b[1]) / whole < WHOLE_PAGE]


def _with_pictures(pages: list[_Page]) -> list[int]:
    """The pages with text and a picture of their own."""
    places = Counter(place for page in pages for place in set(page.pictures))
    return [page.number for page in pages if not page.scan and any(places[p] < SAME_PLACE for p in page.pictures)]


def _tables(page: Any, limits: ReadLimits, tables: list[Table], notes: list[str]) -> list[Any]:
    """The page's ruled tables, added to `tables`; returns where they stand."""
    boxes: list[Any] = []
    for found in page.find_tables():
        made = make_table(laid_out(_cells(found)), limits, page=page.page_number)
        if made is None:
            continue
        boxes.append(found.bbox)
        before = tables[-1] if tables else None
        if before is not None and before.page == page.page_number - 1 and len(boxes) == 1 \
                and list(before.rows[0]) == list(made.rows[0]):  # goes on from the page before
            before.rows += made.rows[:limits.max_rows - len(before.rows)]
            before.total += made.total
            before.page = page.page_number
        else:
            add(tables, made, limits, notes)
    return boxes


def _is_heading(line: _Line, body: float) -> bool:
    return (len(line.text) <= HEADING_CHARS and (line.bold or line.size >= body * HEADING_SIZE)
            and any(c.isalpha() for c in line.text) and not line.text.endswith((".", ",", ";", ":")))


def _passages(pages: list[_Page]) -> list[Passage]:
    """The text of each page under its headings; a section goes on over the page's end."""
    sizes: Counter[float] = sum((p.sizes for p in pages), Counter())
    body = sizes.most_common(1)[0][0] if sizes else 0.0
    found: list[Passage] = []
    heading = ""
    for page in pages:
        block: list[str] = []
        bare = ""  # a heading with nothing under it yet: were it the last, it would be lost
        for line in page.lines:
            if _is_heading(line, body):
                found += cut("\n".join(block) or bare, page.number, heading if block else None)
                heading = bare = line.text
                block = []
            else:
                block.append(line.text)
        found += cut("\n".join(block) or bare, page.number, heading if block else None)
        found += cut(page.aside, page.number)
    return found


@READERS.register("pdf")
def read_pdf(path: Path, limits: ReadLimits) -> Document:
    pdfplumber = require_extra("pdfplumber", "files")
    tables: list[Table] = []
    read: list[_Page] = []
    with pdfplumber.open(path) as pdf:
        pages, notes = first(pdf.pages, limits, "pages")
        for page in pages:
            known = _Page(page.page_number)
            known.sizes.update(round(c["size"], 1) for c in page.chars if str(c.get("text", "")).strip())
            boxes = _tables(page, limits, tables, notes)
            _text(page, boxes, known)
            known.scan = known.sizes.total() < SCAN_CHARS and bool(page.images or not known.sizes)
            known.pictures = _pictures(page)
            read.append(known)
            page.close()
        return Document(kind="pdf", pages=len(pdf.pages), passages=_passages(read), tables=tables, notes=notes,
                        scans=[p.number for p in read if p.scan], unruled=[p.number for p in read if p.unruled],
                        pictures=_with_pictures(read))
