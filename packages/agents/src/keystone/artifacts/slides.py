"""The slides kind: a PowerPoint file. Text is measured before it is placed, so none runs out of its box."""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Pt
from pydantic import Field

from keystone.artifacts.canvas import GRID, INK, MUTED, SOFT, TEXT
from keystone.artifacts.charts import Chart, ChartSpec, plan
from keystone.artifacts.content import (
    Content,
    DocumentSpec,
    Filled,
    TableContent,
    TableSpec,
    brand_mark,
    clean,
    column_widths,
    figures,
    filled,
    table,
)
from keystone.artifacts.diagrams.fit import Room
from keystone.artifacts.diagrams.spec import DiagramSpec
from keystone.artifacts.diagrams.spec import plan as plan_diagram
from keystone.artifacts.drawing import draw, in_words, png, row_height
from keystone.artifacts.kinds import ARTIFACT_KINDS, ArtifactKind, ArtifactSpec, File, Made, file_name
from keystone.artifacts.material import Material
from keystone.core.words import phrase
from keystone.verify.schemas import Figure

WIDTH, HEIGHT, EDGE = 960.0, 540.0, 48.0
TOP, BOTTOM = 124.0, 488.0
ROWS, COLUMNS, COLUMNS_BESIDE = 10, 6, 4
LONGEST_TITLE, LONGEST_BULLET, LONGEST_BESIDE = 90, 200, 130
DRAWN, ABOVE_DIAGRAM = 620.0, 42.0
"""How wide a picture is drawn before it is made as large as its place, and what a diagram's title takes of it."""
TITLE_ONLY = 5
"""The default template's layout that has a title and nothing else."""
ABOUT = phrase("About the data")
SMALLEST, BETWEEN = 11.0, 8.0
"""The size below which no bullet is written, and the room after each."""
SMALLEST_NAME, AROUND_BARS = 8.0, 40.0
"""The size below which nobody reads a chart's names from a slide, and what its title takes of its height at least."""
_NUMBERS = ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")
_SLIDES = re.compile(rf"(?P<about>\b(?:to|than|about|around|most|least|or|slide|slides)\s+|[-–/])?"
                     rf"\b(?P<n>\d{{1,2}}|{'|'.join(_NUMBERS)})(?:[\s-]+(?!(?:of|or|to|and)\b)[a-z]+)?[\s-]+"
                     r"(?:slides\b|slide[\s-]+(?:deck|presentation)\b)", re.IGNORECASE)


def slides_asked(text: str) -> int | None:
    """How many slides a request in English asks for; None where it leaves that open or says two things."""
    found = {None if m["about"] else _NUMBERS.index(n) + 2 if (n := m["n"].lower()) in _NUMBERS else int(n)
             for m in _SLIDES.finditer(text)}
    return found.pop() if len(found) == 1 else None


def most_bars(chart: Chart, body: Box) -> int | None:
    """How many of a chart's names can be read at the size it has on a slide; None: all of them."""
    if chart.positions is not None or chart.form not in ("bars", "columns", "stacked"):
        return None
    room = body.height * TEXT / SMALLEST_NAME - AROUND_BARS
    most = int(room / row_height(chart))
    return most if len(chart.labels) > most else None


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    width: float
    height: float

    def emu(self) -> tuple[Pt, Pt, Pt, Pt]:
        return Pt(self.x), Pt(self.y), Pt(self.width), Pt(self.height)


def _beside_marks(box: Box) -> Box:
    return Box(0, 0, box.width - 16, box.height)


def slide_body(figures: bool, beside: bool) -> tuple[Box, Box]:
    """Where a slide's words go and where what it shows does, below its large figures if it has any."""
    top = TOP + (96 if figures else 0)
    body = Box(EDGE, top, WIDTH - 2 * EDGE, BOTTOM - top)
    if not beside:
        return body, body
    return Box(EDGE, top, 300, body.height), Box(EDGE + 324, top, body.width - 324, body.height)


def room_on(body: Box) -> Room:
    """What a diagram may take up on the drawing that is then made as large as the body."""
    wide = min(body.width, DRAWN)
    return Room(wide, body.height * wide / body.width - ABOVE_DIAGRAM, most=1.2)


def rgb(color: str) -> RGBColor:
    return RGBColor(*bytes.fromhex(color.lstrip("#")))  # type: ignore[no-untyped-call]


class SlideSpec(ArtifactSpec):
    """One slide: a title that says the point, and what shows it: a chart, table or diagram, beside its bullets."""

    title: str = Field(description=f"the point of the slide, up to {LONGEST_TITLE} characters, figures as references")
    bullets: list[str] = Field(default_factory=list, max_length=6, description="short points, figures as references")
    figures: list[Figure] = Field(default_factory=list, max_length=4, description="figures to show large")
    chart: ChartSpec | None = Field(None, description="in place of a table: a slide has room for one of them")
    table: TableSpec | None = Field(None, description=(
        f"in place of a chart: up to {ROWS} rows and {COLUMNS} columns, {COLUMNS_BESIDE} beside bullets"))
    diagram: DiagramSpec | None = Field(None, description=(
        "in place of a chart or a table: a slide has room for few boxes, about five in a row, three below each other"))
    notes: str = Field("", description="what to say to it, figures as references")


class SlidesSpec(DocumentSpec):
    subtitle: str = Field("", description="who or what it is for")
    slides: list[SlideSpec] = Field(min_length=1, max_length=30)

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        wanted, there = slides_asked(material.asked), len(self.slides)
        if wanted and not max(wanted - 2, 1) <= there <= wanted:  # code adds the first slide, and the one on the data
            yield "slides", f"{wanted} slides were asked for and there are {there}: write {wanted}"
        for n, slide in enumerate(self.slides):
            at = f"slides[{n}]"
            shown = sum(one is not None for one in (slide.chart, slide.table, slide.diagram))
            if not (shown or slide.bullets or slide.figures):
                yield at, "the slide is empty: fill it or leave it out"
            if shown > 1:
                yield at, "a slide has room for one chart, table or diagram: make a slide for each"
            if len(material.text(slide.title)) > LONGEST_TITLE:
                yield f"{at}.title", f"longer than {LONGEST_TITLE} characters"
            most = LONGEST_BESIDE if shown else LONGEST_BULLET
            for i, bullet in enumerate(slide.bullets):
                if len(material.text(bullet)) > most:
                    yield f"{at}.bullets[{i}]", f"longer than {most} characters: say it shorter, or in the notes"
            if slide.chart is not None:
                wrong = [why for _, why in slide.chart.problems(material)]
                yield from ((f"{at}.chart", why) for why in wrong)
                room = slide_body(bool(slide.figures), bool(slide.bullets))[1]
                if not wrong and (names := most_bars(plan(slide.chart, material), room)) is not None:
                    yield f"{at}.chart", (f"its names would be too small to read on a slide: set `top` to {names} or "
                                          "less, or make it more slides")
            if slide.diagram is not None:
                drawn = room_on(slide_body(bool(slide.figures), bool(slide.bullets))[1])
                yield from ((f"{at}.diagram.{place}".rstrip("."), why)
                            for place, why in slide.diagram.faults(material, drawn))
            if slide.table is not None:
                columns = COLUMNS_BESIDE if slide.bullets else COLUMNS
                yield from ((f"{at}.table", why) for why in slide.table.faults(material, ROWS, columns))


@ARTIFACT_KINDS.register("slides")
class SlidesKind(ArtifactKind):
    name = "slides"
    about = ("slides to present (.pptx): points, large figures, charts, diagrams and small tables of their own, with "
             "speaker notes")
    guide = ("One slide makes one point, and its title says it. Few words: what is spoken goes to `notes`. Put a chart "
             "where there is something to see. Begin with what the audience must know, not with how it was found.")
    spec = SlidesSpec

    def make(self, spec: SlidesSpec, material: Material) -> Made:
        parts = [Content(material.text(s.title), [], figures(material, s.figures),
                         [*([plan(s.chart, material)] if s.chart else []),
                          *([plan_diagram(s.diagram, material)] if s.diagram else [])],
                         [table(material, s.table)] if s.table else [],
                         [material.text(b) for b in s.bullets], material.text(s.notes)) for s in spec.slides]
        subtitle = material.text(spec.subtitle)
        document = filled(spec, parts, material, subtitle, material.say(ABOUT))
        deck = Deck(document, material)
        deck.opening(subtitle)
        for part in parts:
            deck.slide(part)
        deck.about()
        return Made(document.title, [File(file_name(document.title, "pptx"), deck.finish())],
                    {"slides": deck.count, **document.record()}, notes=document.notes)


class Deck:
    def __init__(self, document: Filled, material: Material) -> None:
        self.document, self.material, self.font = document, material, document.font
        self.deck = Presentation()
        self.deck.slide_width, self.deck.slide_height = Pt(WIDTH), Pt(HEIGHT)
        self.deck.core_properties.title = clean(document.title)[:255]
        self.deck.core_properties.author = clean(material.brand.name or "")[:255]
        self.layout = self.deck.slide_layouts[TITLE_ONLY]
        for one in list(self.layout.placeholders):
            if one.placeholder_format.idx == 0:
                one.left, one.top, one.width, one.height = Box(EDGE, 34, WIDTH - 2 * EDGE, 76).emu()
            else:
                one._element.getparent().remove(one._element)

    @property
    def count(self) -> int:
        return len(self.deck.slides)

    def _new(self, title: str, box: Box | None = None, size: float = 28) -> Any:
        slide = self.deck.slides.add_slide(self.layout)
        shape = slide.shapes.title
        box = box or Box(EDGE, 34, WIDTH - 2 * EDGE, 76)
        shape.left, shape.top, shape.width, shape.height = box.emu()
        size = self._size([title], box, size, 18, bold=True)
        self._write(shape.text_frame, [title], size, self.material.theme.accent, bold=True, anchor=MSO_ANCHOR.MIDDLE)
        self._foot(slide)
        return slide

    def _foot(self, slide: Any) -> None:
        brand = self.material.brand
        left = "  ·  ".join(text for text in (brand.name, brand.footer) if text)
        if left:
            self._text(slide, Box(EDGE, 504, 640, 20), [self.font.cut(left, 10, 630)], 10, MUTED)
        self._text(slide, Box(WIDTH - EDGE - 60, 504, 60, 20), [str(self.count)], 10, MUTED, align=PP_ALIGN.RIGHT)

    def _size(self, texts: list[str], box: Box, most: float, least: float, *, bold: bool = False,
              after: float = 0) -> float:
        """The largest size at which the texts fit into the box."""
        size = most
        while size > least and not self._fits(texts, box, size, bold=bold, after=after):
            size -= 1
        return size

    def _fits(self, texts: list[str], box: Box, size: float, *, bold: bool = False, after: float = 0) -> bool:
        lines = sum(len(self.font.lines(t, size, box.width - size, 99, bold=bold)) or 1 for t in texts)
        return lines * size * 1.2 + len(texts) * after <= box.height

    def _write(self, frame: Any, texts: list[str], size: float, color: str, *, bold: bool = False,
               align: Any = PP_ALIGN.LEFT, anchor: Any = MSO_ANCHOR.TOP, after: float = 0) -> None:
        frame.word_wrap = True
        frame.vertical_anchor = anchor
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        for n, text in enumerate(texts):
            paragraph = frame.paragraphs[0] if n == 0 else frame.add_paragraph()
            paragraph.alignment = align
            paragraph.space_after = Pt(after)
            run = paragraph.add_run()
            run.text = clean(text)
            run.font.name, run.font.size, run.font.bold = self.font.family, Pt(size), bold
            run.font.color.rgb = rgb(color)

    def _text(self, slide: Any, box: Box, texts: list[str], size: float, color: str = INK, **how: Any) -> None:
        self._write(slide.shapes.add_textbox(*box.emu()).text_frame, texts, size, color, **how)

    def opening(self, subtitle: str) -> None:
        slide = self._new(self.document.title, Box(EDGE, 170, WIDTH - 2 * EDGE, 110), 40)
        if subtitle:
            self._text(slide, Box(EDGE, 292, WIDTH - 2 * EDGE, 60), [subtitle], 20, SOFT)
        if (mark := brand_mark(self.material)) is not None:
            slide.shapes.add_picture(io.BytesIO(mark), Pt(EDGE), Pt(EDGE), height=Pt(40))

    def slide(self, part: Content) -> None:
        slide = self._new(part.heading)
        if part.figures:
            self._tiles(slide, part.figures, TOP)
        words, body = slide_body(bool(part.figures), bool(part.bullets and (part.pictures or part.tables)))
        if part.bullets:
            self._bullets(slide, words, part.bullets)
        for shown in part.pictures:
            picture = png(draw(shown, self.material.theme, self.font, self.material.number, min(body.width, DRAWN),
                               room_on(body)), 3)
            self._picture(slide, body, picture, shown.title, in_words(shown, self.material))
        for one in part.tables:
            self._table(slide, body, one)
        if part.notes:
            slide.notes_slide.notes_text_frame.text = clean(part.notes)

    def _bullets(self, slide: Any, box: Box, texts: list[str]) -> None:
        size = self._size(texts, _beside_marks(box), 20, SMALLEST, after=BETWEEN)
        self._text(slide, box, texts, size, after=BETWEEN)
        for paragraph in slide.shapes[-1].text_frame.paragraphs:
            properties = paragraph._p.get_or_add_pPr()
            properties.set("marL", str(int(Pt(16))))
            properties.set("indent", str(-int(Pt(16))))
            mark = properties.makeelement(f"{{{properties.nsmap['a']}}}buChar", {"char": "•"})
            properties.append(mark)

    def _tiles(self, slide: Any, wanted: list[tuple[str, str]], top: float) -> None:
        wide = (WIDTH - 2 * EDGE - 16 * (len(wanted) - 1)) / len(wanted)
        for n, (value, label) in enumerate(wanted):
            x = EDGE + n * (wide + 16)
            rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(x), Pt(top), Pt(wide), Pt(1))
            rule.fill.solid()
            rule.fill.fore_color.rgb = rgb(GRID)
            rule.line.fill.background()
            rule._element.remove(rule._element.find(qn("p:style")))
            size = min(30.0, 30.0 * (wide - 8) / max(self.font.width(value, 30, bold=True), 1))
            self._text(slide, Box(x, top + 8, wide, 38), [value], size, bold=True)
            box = Box(x, top + 48, wide, 34)
            self._text(slide, box, [label], self._size([label], box, 13, 9), SOFT)

    def _picture(self, slide: Any, box: Box, data: bytes, title: str, words: str) -> None:
        picture = slide.shapes.add_picture(io.BytesIO(data), Pt(box.x), Pt(box.y))
        scale = min(Pt(box.width) / picture.width, Pt(box.height) / picture.height)
        picture.width, picture.height = int(picture.width * scale), int(picture.height * scale)
        picture.left = Pt(box.x) + (Pt(box.width) - picture.width) // 2
        about = picture._element.nvPicPr.cNvPr
        about.set("descr", clean(words))
        about.set("title", clean(title))

    def _table(self, slide: Any, box: Box, content: TableContent) -> None:
        grid, y = content.grid, box.y
        if content.title:
            self._text(slide, Box(box.x, y, box.width, 20), [self.font.cut(content.title, 13, box.width, bold=True)],
                       13, bold=True)
            y += 24
        rows = [[c.label for c in grid.columns], *grid.shown]
        for lines in (1, 2):
            row = min(28.0, (box.y + box.height - y - 18) / (len(rows) + lines - 1))
            size = min(12.0, row * 0.5)
            widths = column_widths(content, self.font, box.width, size, 14)
            if all(self.font.width(label, size, bold=True) <= wide - 12
                   for label, wide in zip(rows[0], widths, strict=True)):
                break
        tall = row * (len(rows) + lines - 1)
        shape = slide.shapes.add_table(len(rows), len(grid.columns), *Box(box.x, y, sum(widths), tall).emu())
        shape.table.horz_banding = False
        for column, width in zip(shape.table.columns, widths, strict=True):
            column.width = Pt(width)
        for r, texts in enumerate(rows):
            shape.table.rows[r].height = Pt(row * lines if r == 0 else row)
            for c, text in enumerate(texts):
                cell = shape.table.cell(r, c)
                cell.fill.background()
                fits = " ".join(self.font.lines(text, size, widths[c] - 12, lines if r == 0 else 1, bold=r == 0))
                self._write(cell.text_frame, [fits], size, SOFT if r == 0 else INK, bold=r == 0,
                            align=PP_ALIGN.RIGHT if grid.columns[c].numeric else PP_ALIGN.LEFT)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = cell.margin_right = Pt(6)
                cell.margin_top = cell.margin_bottom = 0
        if content.remark:
            self._text(slide, Box(box.x, y + tall + 3, box.width, 14), [content.remark], 10, MUTED)

    def about(self) -> None:
        """Where the figures come from, last; on as many slides as it takes."""
        lines = [*self.document.caveats, *self.document.sources]
        box = Box(EDGE, TOP, WIDTH - 2 * EDGE, BOTTOM - TOP)
        while lines:
            here = next((n for n in range(len(lines), 1, -1) if self._fits(
                lines[:n], _beside_marks(box), SMALLEST, after=BETWEEN)), 1)
            self._bullets(self._new(self.material.say(ABOUT)), box, lines[:here])
            lines = lines[here:]

    def finish(self) -> bytes:
        out = io.BytesIO()
        self.deck.save(out)
        return out.getvalue()
