"""Lays a filled document out as a Word file, with Word's own headings, lists and tables, so it can be worked on."""

from __future__ import annotations

import io
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from keystone.artifacts.canvas import GRID, MUTED, SOFT
from keystone.artifacts.content import (
    MOST_TILES,
    PAGE_NUMBER,
    SOURCES,
    TO_KNOW,
    Content,
    Filled,
    TableContent,
    brand_mark,
    clean,
    column_widths,
)
from keystone.artifacts.drawing import draw, in_words, png
from keystone.artifacts.material import Material
from keystone.artifacts.pdf import MARGIN

PICTURE = 460.0
FIELD = "\0"
"""Stands for the page's number until Word's own field for it is put there."""


def rgb(color: str) -> RGBColor:
    return RGBColor(*bytes.fromhex(color.lstrip("#")))


def write(document: Filled, material: Material) -> bytes:
    made = Document()
    brand, theme = material.brand, material.theme
    _dress(made, document, material)
    made.core_properties.title = clean(document.title)[:255]
    made.core_properties.author = clean(brand.name or "")[:255]
    made.core_properties.comments = ""
    page = made.sections[0]
    page.page_width, page.page_height = (Mm(215.9), Mm(279.4)) if theme.page == "letter" else (Mm(210), Mm(297))
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Pt(MARGIN)
    room = page.page_width.pt - 2 * MARGIN
    _around(page, material)
    made.add_heading(clean(document.title), 0)
    for part in document.parts:
        _part(made, part, document, material, room)
    if document.caveats:
        made.add_heading(clean(material.say(TO_KNOW)), 1)
        for caveat in document.caveats:
            made.add_paragraph(clean(caveat), "List Bullet")
    for n, line in enumerate(document.sources):
        _small(made.add_paragraph(), material.say(SOURCES, line) if n == 0 else line)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def _dress(made: Any, document: Filled, material: Material) -> None:
    """The theme's font and colour on Word's own styles."""
    for name, size in (("Normal", 10), ("Title", 20), ("Heading 1", 13), ("List Bullet", 10)):
        style = made.styles[name]
        style.font.name, style.font.size = document.font.family, Pt(size)
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for theme in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{theme}"), None)
        for script in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            fonts.set(qn(script), document.font.family)
        if name in ("Title", "Heading 1"):
            style.font.color.rgb, style.font.bold = rgb(material.theme.accent), True
    border = made.styles["Title"].element.find(f".//{qn('w:pBdr')}")
    if border is not None:
        border.getparent().remove(border)


def _around(page: Any, material: Material) -> None:
    brand, head = material.brand, page.header.paragraphs[0]
    if (mark := brand_mark(material)) is not None:
        head.add_run().add_picture(io.BytesIO(mark), height=Pt(16))
        head.add_run(" ")
    if brand.name:
        _small(head, brand.name)
    foot = page.footer.paragraphs[0]
    before, _, after = material.say(PAGE_NUMBER, FIELD).partition(FIELD)
    _small(foot, f"{brand.footer}  ·  {before}" if brand.footer else before)
    foot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = foot.add_run()
    run.font.size, run.font.color.rgb = Pt(8.5), rgb(MUTED)
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        part = OxmlElement("w:fldChar" if kind else "w:instrText")
        if kind:
            part.set(qn("w:fldCharType"), kind)
        part.text = text
        run._r.append(part)
    if after:
        _small(foot, after)


def _small(paragraph: Any, text: str) -> None:
    run = paragraph.add_run(clean(text))
    run.font.size, run.font.color.rgb = Pt(8.5), rgb(SOFT)
    paragraph.paragraph_format.space_after = Pt(3)


def _part(made: Any, part: Content, document: Filled, material: Material, room: float) -> None:
    if part.heading:
        made.add_heading(clean(part.heading), 1)
    for text in part.paragraphs:
        made.add_paragraph(clean(text))
    if part.figures:
        _tiles(made, part.figures)
    for shown in part.pictures:
        drawing = draw(shown, material.theme, document.font, material.number, PICTURE)
        picture = made.add_picture(io.BytesIO(png(drawing)), width=Pt(min(PICTURE, room)))
        about = picture._inline.docPr
        about.set("descr", clean(in_words(shown, material)))
        about.set("title", clean(shown.title))
    for one in part.tables:
        _table(made, one, document, room)
    for text in part.bullets:
        made.add_paragraph(clean(text), "List Bullet")


def _tiles(made: Any, figures: list[tuple[str, str]]) -> None:
    across = min(len(figures), MOST_TILES)
    table = made.add_table(rows=-(-len(figures) // across), cols=across)
    for n, (shown, label) in enumerate(figures):
        cell = table.cell(n // across, n % across)
        run = cell.paragraphs[0].add_run(clean(shown))
        run.font.size, run.font.bold = Pt(16), True
        cell.paragraphs[0].paragraph_format.space_after = Pt(0)
        _small(cell.add_paragraph(), label)


def _table(made: Any, content: TableContent, document: Filled, room: float) -> None:
    grid = content.grid
    if content.title:
        title = made.add_paragraph()
        title.add_run(clean(content.title)).bold = True
        title.paragraph_format.keep_with_next = True
        title.paragraph_format.space_after = Pt(3)
    table = made.add_table(rows=1, cols=len(grid.columns))
    table.autofit = False
    widths = column_widths(content, document.font, room, 9, 14)
    for one, width in zip(table.columns, widths, strict=True):
        one.width = Pt(width)
    _ruled(table._tbl.tblPr, "w:tblBorders", GRID, "w:bottom", "w:insideH")
    for at, (cells, texts) in enumerate(zip([table.rows[0].cells, *(table.add_row().cells for _ in grid.shown)],
                                            [[c.label for c in grid.columns], *grid.shown], strict=True)):
        for cell, text, column, width in zip(cells, texts, grid.columns, widths, strict=True):
            cell.width = Pt(width)
            paragraph = cell.paragraphs[0]
            run = paragraph.add_run(clean(text))
            run.font.size, run.font.bold = Pt(9), at == 0
            if at == 0:
                _ruled(cell._tc.get_or_add_tcPr(), "w:tcBorders", SOFT, "w:bottom")
            paragraph.paragraph_format.space_after = Pt(1)
            if column.numeric:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    repeated = OxmlElement("w:tblHeader")
    repeated.set(qn("w:val"), "true")
    table.rows[0]._tr.get_or_add_trPr().append(repeated)
    _small(made.add_paragraph(), content.remark or "")


def _ruled(properties: Any, borders: str, color: str, *edges: str) -> None:
    """Thin lines of one colour along these edges of a table or a cell, and none along the others. Word takes a file
    for damaged where what is said of a table stands in another order than its own."""
    around = OxmlElement(borders)
    for edge in edges:
        line = OxmlElement(edge)
        for name, value in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", color.lstrip("#"))):
            line.set(qn(f"w:{name}"), value)
        around.append(line)
    properties.insert_element_before(around, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook")
