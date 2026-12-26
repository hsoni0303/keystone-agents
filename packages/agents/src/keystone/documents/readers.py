"""One reader per kind of file, in `READERS`: `(path, limits) -> Document`. Register your own with
`@READERS.register("eml")` and name its endings in `ENDINGS`. Readers run in a process of their own (see `worker`)."""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from itertools import islice
from pathlib import Path
from typing import Any

from keystone.core.errors import require_extra
from keystone.documents import drawing as _drawing  # noqa: F401  (registers its reader)
from keystone.documents import pdf as _pdf  # noqa: F401  (registers its reader)
from keystone.documents.building import PICTURE, READERS, add, cut, filled, first, laid_out, make_table
from keystone.documents.config import ReadLimits
from keystone.documents.markdown import read_markdown
from keystone.documents.model import Document, DocumentError, Passage, Table
from keystone.documents.tabular import AsWritten

ENDINGS: dict[str, str] = {
    ".pdf": "pdf", ".docx": "word", ".pptx": "slides", ".xlsx": "sheet", ".xlsm": "sheet", ".xls": "sheet",
    ".xlsb": "sheet", ".ods": "sheet", ".csv": "csv", ".tsv": "csv", ".txt": "text", ".md": "markdown", ".log": "text",
    ".html": "html", ".htm": "html", ".png": "picture", ".jpg": "picture", ".jpeg": "picture", ".webp": "picture",
}
"""File ending -> the reader's name."""


def _some(lines: Iterable[Sequence[Any]], limits: ReadLimits) -> tuple[list[Sequence[Any]], int]:
    """The filled lines, as many as a table keeps and a few for its title and header, and how many there are."""
    some = (line for line in lines if filled(line))
    kept = list(islice(some, limits.max_rows + 50))
    return kept, len(kept) + sum(1 for _ in some)


def _office(path: Path, limits: ReadLimits) -> None:
    """An Office file is a zip: refuse one that unpacks to far more than it seems."""
    try:
        with zipfile.ZipFile(path) as archive:
            size = sum(i.file_size for i in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise DocumentError("it is not a file of that kind, is damaged, or has a password") from exc
    if size > limits.max_unpacked_bytes:
        raise DocumentError(f"it unpacks to more than {limits.max_unpacked_bytes:,} bytes")


WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _opened(body: Any) -> bool:
    """Take what was inserted while changes are tracked, and what stands in content controls, out of what is around
    it: the library passes over both. Whether there are tracked changes; they are read as if accepted."""
    tracked = False
    for one in [*body.iter(*(WORD + name for name in ("ins", "moveTo", "del", "moveFrom", "sdt", "smartTag",
                                                      "customXml")))]:
        around, name = one.getparent(), one.tag.removeprefix(WORD)
        if around is None or around.tag in (f"{WORD}rPr", f"{WORD}trPr"):  # says that a mark or a row is new
            continue
        tracked = tracked or name in ("ins", "moveTo", "del", "moveFrom")
        inside = one.find(f"{WORD}sdtContent") if name == "sdt" else one
        gone = name in ("del", "moveFrom") or one.find(f"{WORD}sdtPr/{WORD}showingPlcHdr") is not None
        for part in [] if gone or inside is None else list(inside):
            one.addprevious(part)
        around.remove(one)
    return tracked


@READERS.register("word")
def read_word(path: Path, limits: ReadLimits) -> Document:
    docx = require_extra("docx", "files")
    _office(path, limits)
    tables: list[Table] = []
    notes: list[str] = []
    found: list[Passage] = []
    heading = ""
    block: list[str] = []
    file = docx.Document(str(path))
    if _opened(file.element.body):
        notes.append("changes are tracked in it: it was read as if all of them were accepted")
    for item in file.iter_inner_content():
        if hasattr(item, "rows"):
            cells = [[(c._tc, c.text.strip()) for c in row.cells] for row in item.rows]
            add(tables, make_table(laid_out(cells), limits, title=heading or None), limits, notes)
        elif re.match(r"(?i)heading|title", (item.style.name if item.style is not None else "") or ""):
            found += cut("\n".join(block), heading=heading)
            heading, block = item.text.strip(), []
        else:
            block.append(item.text)
    found += cut("\n".join(block), heading=heading)
    if count := len(file.element.body.xpath(".//pic:pic | .//c:chart")):
        notes.append(f"pictures and charts in it were not read: {count}")
    return Document(kind="word", passages=found, tables=tables, notes=notes)


def _shapes(shapes: Any) -> Iterator[Any]:
    for shape in shapes:
        if hasattr(shape, "shapes"):  # a group
            yield from _shapes(shape.shapes)
        else:
            yield shape


def _spanned(table: Any) -> list[list[tuple[Any, str]]]:
    """Every place in a slide's table with the cell that covers it."""
    grid = [[((r, c), cell.text.strip()) for c, cell in enumerate(row.cells)] for r, row in enumerate(table.rows)]
    for r, row in enumerate(table.rows):
        for c, cell in enumerate(row.cells):
            if cell.is_merge_origin:
                for dr in range(cell.span_height):
                    for dc in range(cell.span_width):
                        grid[r + dr][c + dc] = grid[r][c]
    return grid


def _chart(chart: Any, limits: ReadLimits, title: str, page: int) -> Table | None:
    """The figures a chart was drawn from, a column for each series."""
    if not len(chart.plots):
        return None
    named = chart.chart_title.text_frame.text.strip() if chart.has_title and chart.chart_title.has_text_frame else ""
    plot = chart.plots[0]
    series = [(s.name or "", list(s.values)) for s in plot.series]
    lines = [["category", *(name for name, _ in series)],
             *([str(category), *("" if i >= len(v) or v[i] is None else v[i] for _, v in series)]
               for i, category in enumerate(plot.categories))]
    return make_table(lines, limits, title=": ".join(t for t in (title, named) if t) or None, page=page)


@READERS.register("slides")
def read_slides(path: Path, limits: ReadLimits) -> Document:
    pptx = require_extra("pptx", "files")
    _office(path, limits)
    show = pptx.Presentation(str(path))
    every = list(show.slides)
    slides, notes = first(every, limits, "slides")
    found: list[Passage] = []
    tables: list[Table] = []
    pictures: list[int] = []
    for number, slide in enumerate(slides, 1):
        title = slide.shapes.title.text_frame.text.strip() if slide.shapes.title is not None else ""
        block = []
        for shape in _shapes(slide.shapes):
            if getattr(shape, "has_table", False):
                add(tables, make_table(laid_out(_spanned(shape.table)), limits, title=title or None, page=number),
                    limits, notes)
            elif getattr(shape, "has_chart", False):
                add(tables, _chart(shape.chart, limits, title, number), limits, notes)
            elif shape._element.tag.endswith("}pic"):
                if (shape.width or 0) * (shape.height or 0) >= PICTURE * show.slide_width * show.slide_height:
                    pictures.append(number)
            elif shape.has_text_frame and shape.text_frame.text.strip() not in ("", title):
                block.append(shape.text_frame.text)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None \
                and (said := slide.notes_slide.notes_text_frame.text.strip()):
            block.append(f"Speaker notes: {said}")
        found += cut("\n".join(block) or title, number, title)
    return Document(kind="slides", pages=len(every), passages=found, tables=tables, notes=notes, pictures=pictures)


def _cell(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dt.date | dt.time):
        return value.isoformat()
    return str(value) if isinstance(value, dt.timedelta) else value.strip() if isinstance(value, str) else value


@READERS.register("sheet")
def read_sheet(path: Path, limits: ReadLimits) -> Document:
    calamine = require_extra("python_calamine", "files")
    if zipfile.is_zipfile(path):
        _office(path, limits)
    book = calamine.CalamineWorkbook.from_path(str(path))
    tables: list[Table] = []
    found: list[Passage] = []
    notes: list[str] = []
    for name in book.sheet_names:
        sheet = book.get_sheet_by_name(name)
        lines, total = _some(([_cell(c) for c in line] for line in sheet.iter_rows()), limits)
        table = make_table(lines, limits, title=name, total=total)
        add(tables, table, limits, notes)
        if table is None:
            found += cut("\n".join(" ".join(map(str, filled(line))) for line in lines), heading=name)
    return Document(kind="sheet", pages=len(book.sheet_names), passages=found, tables=tables, notes=notes)


def _decoded(path: Path) -> str:
    raw = path.read_bytes()
    if b"\x00" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise DocumentError("it is not a text file")
    for encoding in ("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


_NUMBER = re.compile(r"(?P<before>\D{0,2}?)(?P<whole>\d{1,3}(?:\.\d{3})+|\d+)(?:,(?P<part>\d+))?(?P<after>\s?\D?)")
_COMMA = re.compile(r"\D{0,2}(?:\d+,(?:\d{1,2}|\d{4,})|\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3}){2,})\s?\D?")
_POINT = re.compile(r"\D{0,2}(?:\d+\.(?:\d{1,2}|\d{4,})|0\.\d+|\d{4,}\.\d+|\d{1,3}(?:,\d{3})+(?:\.\d+)?)\s?\D?")
"""Numbers that can only be meant with a decimal comma, and only with a decimal point."""
_EITHER = re.compile(r"\D{0,2}\d{1,3}\.\d{3}\s?\D?")
UNSURE = "it doesn't show whether 1.234 is a thousand or a decimal in it: such numbers were left as they are written"


def _with_points(lines: list[Sequence[Any]], delimiter: str) -> tuple[list[Sequence[Any]], str | None]:
    """The lines of a file whose cells aren't parted by commas, its numbers with a decimal point; a note where nothing
    says which they have."""
    cells = [c for line in lines for c in line]
    comma, point = any(map(_COMMA.fullmatch, cells)), any(map(_POINT.fullmatch, cells))
    if comma and not point:
        return [[_pointed(c) for c in line] for line in lines], None
    if point or delimiter != ";" or not any(map(_EITHER.fullmatch, cells)):
        return lines, None
    return [[AsWritten(c) if _EITHER.fullmatch(c) else c for c in line] for line in lines], UNSURE


def _pointed(cell: str) -> str:
    m = _NUMBER.fullmatch(cell)
    return cell if m is None else (m["before"] + m["whole"].replace(".", "") + (f".{m['part']}" if m["part"] else "")
                                   + m["after"])


@READERS.register("csv")
def read_csv(path: Path, limits: ReadLimits) -> Document:
    text = _decoded(path)
    try:
        dialect: Any = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    lines, total = _some(([c.strip() for c in line] for line in csv.reader(io.StringIO(text), dialect)), limits)
    lines, note = (lines, None) if dialect.delimiter == "," else _with_points(lines, dialect.delimiter)
    table = make_table(lines, limits, total=total)
    return Document(kind="csv", tables=[table] if table else [], passages=[] if table else cut(text),
                    notes=[note] if note else [])


@READERS.register("text")
def read_text(path: Path, limits: ReadLimits) -> Document:
    return Document(kind="text", passages=cut(_decoded(path)))


FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
"""The settings many tools keep on top of a Markdown file."""


@READERS.register("markdown")
def read_markdown_file(path: Path, limits: ReadLimits) -> Document:
    text = _decoded(path)
    front = FRONT.match(text)
    passages, tables = read_markdown(text[front.end():] if front else text, None, limits)
    return Document(kind="markdown", passages=[*(cut(front.group(1)) if front else []), *passages], tables=tables)


@READERS.register("html")
def read_html(path: Path, limits: ReadLimits) -> Document:
    """The page's main text, without menus and footers."""
    trafilatura = require_extra("trafilatura", "web")
    config = require_extra("trafilatura.settings", "web").use_config()
    config.set("DEFAULT", "MIN_EXTRACTED_SIZE", "0")  # else a short page comes back without headings and tables
    found = trafilatura.extract(path.read_bytes(), output_format="markdown", include_comments=False,
                                include_formatting=True, include_tables=True, favor_recall=True, config=config)
    passages, tables = read_markdown(found or "", None, limits)
    return Document(kind="html", passages=passages, tables=tables)
