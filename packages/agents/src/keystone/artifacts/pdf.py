"""Lays a filled document out as PDF."""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from xml.sax.saxutils import escape

import pypdfium2 as pdfium
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    HRFlowable,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
)

from keystone.artifacts.canvas import GRID, INK, MUTED, SOFT
from keystone.artifacts.content import (
    MOST_TILES,
    PAGE_NUMBER,
    SOURCES,
    TO_KNOW,
    Content,
    Filled,
    TableContent,
    brand_mark,
    column_widths,
)
from keystone.artifacts.diagrams.diagram import Diagram
from keystone.artifacts.diagrams.fit import PAGE, Room
from keystone.artifacts.drawing import Drawn, draw
from keystone.artifacts.fonts import Font, file_of
from keystone.artifacts.kinds import ArtifactError
from keystone.artifacts.material import Material
from keystone.artifacts.scripts import with_pictures

MARGIN = 56.0
CELL = 8.5
BELOW_HEADING = 90.0
"""Room there must be on a page for a heading or a table to begin on it."""
HIGHEST = 600.0
A_FEW_LINES = 180.0
"""A last page less than a quarter full is not worth turning to: the diagrams are drawn smaller to do without it."""
SMALLER = (0.9, 0.8, 0.7)


class _Pages(BaseDocTemplate):  # type: ignore[misc]
    """Pages with a head and foot, and headings as bookmarks."""

    used = 0.0
    """How much of the last page is filled."""

    def afterFlowable(self, flowable: Flowable) -> None:
        self.used = self.pagesize[1] - MARGIN - self.frame._y if self.frame else 0.0
        if isinstance(flowable, Paragraph) and flowable.style.name == "heading":
            key = f"part{id(flowable)}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(flowable.getPlainText(), key, 0)


def styles(font: Font, accent: str) -> dict[str, ParagraphStyle]:
    text = ParagraphStyle("text", fontName=font.regular, fontSize=10, leading=14.5, textColor=HexColor(INK),
                          spaceAfter=7)

    def of(name: str, **changes: Any) -> ParagraphStyle:
        return ParagraphStyle(name, parent=text, **changes)

    return {
        "text": text,
        "title": of("title", fontName=font.bold, fontSize=20, leading=25, textColor=HexColor(accent), spaceAfter=10),
        "heading": of("heading", fontName=font.bold, fontSize=13, leading=17, textColor=HexColor(accent),
                      spaceBefore=14, spaceAfter=6),
        "caption": of("caption", fontName=font.bold, fontSize=9.5, leading=13, spaceAfter=0),
        "bullet": of("bullet", bulletFontName=font.regular, leftIndent=14, bulletIndent=3, spaceAfter=3),
        "small": of("small", fontSize=8.5, leading=12, textColor=HexColor(SOFT), spaceAfter=3),
        "cell": of("cell", fontSize=CELL, leading=11, spaceAfter=0),
        "number": of("number", fontSize=CELL, leading=11, spaceAfter=0, alignment=TA_RIGHT),
        "label": of("label", fontSize=8.5, leading=11, textColor=HexColor(SOFT), spaceAfter=0),
    }


def write(document: Filled, material: Material) -> tuple[bytes, int]:
    """The PDF, and how many pages it was found to have."""
    best, used = _built(document, material, PAGE)
    pages = page_count(best)
    highest = max((_picture(one, document, material, PAGE).height for part in document.parts for one in part.pictures
                   if isinstance(one, Diagram)), default=0.0)
    for share in SMALLER if highest and pages > 1 and used <= A_FEW_LINES else ():
        try:
            data, _ = _built(document, material, Room(PAGE.width, min(highest, PAGE.height) * share))
        except ArtifactError:  # a diagram could not be read so small
            break
        if (fewer := page_count(data)) < pages:
            return data, fewer
    return best, pages


def _built(document: Filled, material: Material, room: Room) -> tuple[bytes, float]:
    """The PDF with its diagrams drawn for this room, and how much of its last page is filled."""
    out = io.BytesIO()
    brand, theme, font = material.brand, material.theme, document.font
    size = _paper(material)
    width = size[0] - 2 * MARGIN
    pages = _Pages(out, pagesize=size, title=document.title, author=brand.name or "", creator="", producer="",
                   leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=MARGIN,
                   lang=material.language)
    frame = Frame(MARGIN, MARGIN, width, size[1] - 2 * MARGIN, 0, 0, 0, 0)
    pages.addPageTemplates(PageTemplate(frames=[frame], onPage=_around(document, material, size)))
    style = styles(font, theme.accent)
    story: list[Flowable] = [Paragraph(escape(document.title), style["title"])]
    for part in document.parts:
        story += _part(part, document, material, style, room)
    if document.caveats:
        story += [CondPageBreak(BELOW_HEADING), Paragraph(escape(material.say(TO_KNOW)), style["heading"])]
        story += [_bullet(c, style) for c in document.caveats]
    if document.sources:
        story += [Spacer(0, 10), HRFlowable(width="100%", thickness=0.5, color=HexColor(GRID), spaceAfter=6)]
        story += [Paragraph(escape(material.say(SOURCES, line) if n == 0 else line), style["small"])
                  for n, line in enumerate(document.sources)]
    pages.build(story)
    return out.getvalue(), pages.used


def _paper(material: Material) -> tuple[float, float]:
    size: tuple[float, float] = LETTER if material.theme.page == "letter" else A4
    return size


def page_count(data: bytes) -> int:
    made = pdfium.PdfDocument(data)
    try:
        return len(made)
    finally:
        made.close()


def _around(document: Filled, material: Material, size: tuple[float, float]) -> Callable[[Any, Any], None]:
    """What each page has around its text: whose it is at the top, the foot line and the page's number below."""
    brand, font = material.brand, document.font
    mark = brand_mark(material)

    def paint(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFillColor(HexColor(MUTED))
        canvas.setFont(font.regular, 8)
        x, y = MARGIN, size[1] - MARGIN + 18
        if mark is not None:
            image = ImageReader(io.BytesIO(mark))
            wide, tall = image.getSize()
            shown = min(16 * wide / tall, 120)
            canvas.drawImage(image, x, y - 4, shown, 16, mask="auto", preserveAspectRatio=True, anchor="w")
            x += shown + 6
        if brand.name:
            canvas.drawString(x, y, brand.name)
        if doc.page > 1:
            canvas.drawRightString(size[0] - MARGIN, y, font.cut(document.title, 8, size[0] * 0.5))
        if brand.footer:
            canvas.drawString(MARGIN, MARGIN - 26, font.cut(brand.footer, 8, size[0] * 0.65))
        canvas.drawRightString(size[0] - MARGIN, MARGIN - 26, material.say(PAGE_NUMBER, doc.page))
        canvas.restoreState()

    return paint


def _bullet(text: str, style: dict[str, ParagraphStyle]) -> Paragraph:
    return Paragraph(escape(text), style["bullet"], bulletText="•")


def _part(part: Content, document: Filled, material: Material, style: dict[str, ParagraphStyle],
          room: Room) -> list[Flowable]:
    width = _paper(material)[0] - 2 * MARGIN
    pictures = [_picture(one, document, material, room) for one in part.pictures]
    made: list[Flowable] = []
    if part.heading:
        first = pictures[0].height if pictures and not (part.paragraphs or part.figures) else BELOW_HEADING
        made = [CondPageBreak(first + 40), Paragraph(escape(part.heading), style["heading"])]
    made += [Paragraph(escape(text), style["text"]) for text in part.paragraphs]
    if part.figures:
        made += [_tiles(part.figures, document.font, style, width), Spacer(0, 8)]
    for drawing in pictures:
        made += [drawing, Spacer(0, 12)]
    for one in part.tables:
        made += _table(one, document.font, style, width)
    return made + [_bullet(text, style) for text in part.bullets]


def _picture(one: Drawn, document: Filled, material: Material, room: Room) -> Drawing:
    """A chart or a diagram as wide as the text, or smaller when it would not fit on one page."""
    width = _paper(material)[0] - 2 * MARGIN
    drawing = with_pictures(draw(one, material.theme, document.font, material.number, width,
                                 replace(room, width=width)), file_of)
    drawing.renderScale = min(1.0, HIGHEST / drawing.height)
    return drawing


def _tiles(figures: list[tuple[str, str]], font: Font, style: dict[str, ParagraphStyle], width: float) -> Table:
    """Figures shown large, up to four beside each other."""
    across = min(len(figures), MOST_TILES)
    room = width / across - 14
    size = max(9.0, min([18.0] + [18.0 * room / max(font.width(shown, 18, bold=True), 1) for shown, _ in figures]))
    value = ParagraphStyle("value", parent=style["text"], fontName=font.bold, fontSize=size, leading=size * 1.25,
                           spaceAfter=0)
    cells = [[Paragraph(escape(shown), value), Paragraph(escape(label), style["label"])] for shown, label in figures]
    rows = [cells[n:n + across] for n in range(0, len(cells), across)]
    rows[-1] += [[] for _ in range(across - len(rows[-1]))]
    return Table(rows, colWidths=[width / across] * across, style=[
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("LINEABOVE", (0, 0), (-1, -1), 0.75, HexColor(GRID)), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8)])


def _table(content: TableContent, font: Font, style: dict[str, ParagraphStyle], width: float) -> list[Flowable]:
    grid = content.grid
    kinds = ["number" if c.numeric else "cell" for c in grid.columns]
    head = [Paragraph(escape(c.label), ParagraphStyle(f"head-{k}", parent=style[k], fontName=font.bold))
            for c, k in zip(grid.columns, kinds, strict=True)]
    rows = [[Paragraph(escape(text), style[k]) for text, k in zip(row, kinds, strict=True)] for row in grid.shown]
    last = []
    if content.remark:  # a row of the table, so that it never stands alone on the next page
        rows.append([Paragraph(escape(content.remark), style["small"]), *[""] * (len(kinds) - 1)])
        last = [("SPAN", (0, -1), (-1, -1)), ("LINEBELOW", (0, -1), (-1, -1), 0, HexColor("#ffffff")),
                ("NOSPLIT", (0, -2), (-1, -1))]
    widths = column_widths(content, font, width, CELL, 12)
    made: list[Flowable] = [CondPageBreak(BELOW_HEADING)]
    if content.title:
        made.append(Paragraph(escape(content.title), style["caption"]))
    made.append(Table([head, *rows], colWidths=widths, repeatRows=1, hAlign="LEFT", style=[
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.9, HexColor(SOFT)),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, HexColor(GRID)), ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4), *last]))
    return [*made, Spacer(0, 10)]
