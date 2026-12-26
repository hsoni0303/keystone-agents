"""Draws a `Chart` in its form, or a `Diagram`. The result is a ReportLab drawing, which goes into a PDF as vectors, and
out as SVG or PNG."""

from __future__ import annotations

import io
import math
import re
from html import escape
from itertools import pairwise

import pypdfium2 as pdfium
from reportlab.graphics import renderPDF, renderSVG
from reportlab.graphics.shapes import Circle, Drawing, Group, PolyLine, Rect, String, mmult, translate
from reportlab.lib.colors import HexColor

from keystone.artifacts.canvas import (
    BAR,
    GAP,
    GRID,
    INK,
    MOST_HEIGHT,
    MOST_NAMED_POINTS,
    MUTED,
    PLOT_HEIGHT,
    REST,
    ROW,
    SMALL,
    SOFT,
    SURFACE,
    TEXT,
    WIDTH,
    WORDS_FOR,
    Axis,
    Canvas,
    Shown,
    axis,
)
from keystone.artifacts.charts import Chart, Series
from keystone.artifacts.config import Theme
from keystone.artifacts.diagrams import sketch
from keystone.artifacts.diagrams.diagram import Diagram
from keystone.artifacts.diagrams.fit import PAGE, Room
from keystone.artifacts.fonts import Font, file_of, font_for
from keystone.artifacts.material import Material
from keystone.artifacts.scripts import with_marks, with_pictures
from keystone.core.units import split
from keystone.core.words import phrase

Drawn = Chart | Diagram
"""What can stand as a picture in a file."""
KINDS = {"bars": phrase("Bars chart"), "columns": phrase("Columns chart"), "line": phrase("Line chart"),
         "stacked": phrase("Stacked chart"), "share": phrase("Share chart"), "scatter": phrase("Scatter chart"),
         "flow": phrase("Flow diagram"), "tree": phrase("Tree diagram"), "sequence": phrase("Sequence diagram"),
         "amounts": phrase("Amounts diagram")}
TOLD = phrase("{kind}. {title}. {said}.")
TOLD_IN_PART = phrase("{kind}. {title}. {said}; and {more} more.")


def texts(shown_as: Drawn, theme: Theme, shown: Shown) -> list[str]:
    """Every text a drawing of it has, whole: what its font must be able to write."""
    if isinstance(shown_as, Diagram):
        return [*shown_as.texts()]
    chart = shown_as
    font, _ = font_for((), theme)
    drawn = [s.text for s in draw(chart, theme, font, shown).contents if isinstance(s, String)]
    return [*drawn, chart.title, chart.note or "", *chart.labels, *(s.name for s in chart.series),
            *(n for s in chart.series for n in s.names)]


def draw(shown_as: Drawn, theme: Theme, font: Font, shown: Shown, width: float | None = None,
         room: Room | None = None) -> Drawing:
    """The chart or diagram as a drawing of this width; its height follows from what is on it. A diagram is laid out for
    the room it has, and without a width takes what it needs."""
    if isinstance(shown_as, Diagram):
        return sketch.draw(shown_as, theme, font, width, room or (Room(width, PAGE.height) if width else PAGE))
    canvas = Canvas(shown_as, theme, font, shown, width or WIDTH)
    canvas.head()
    if shown_as.form == "share":
        _share(canvas)
    else:
        canvas.legend()
        canvas.y -= 14
        if shown_as.form == "bars" or (shown_as.form in ("columns", "stacked") and _labels_too_wide(canvas)):
            _bars(canvas)
        elif shown_as.form == "scatter":
            _scatter(canvas)
        else:
            _upright(canvas)
    return canvas.finish()


def _whole(chart: Chart) -> bool:
    return split(chart.unit)[0] in ("count", "days")


def _labels_too_wide(canvas: Canvas) -> bool:
    """Whether names under columns would run into each other: they read well beside bars."""
    chart = canvas.chart
    if chart.positions is not None:
        return False
    slot = (canvas.width - 60) / len(chart.labels)
    return any(canvas.font.width(line, SMALL) > slot - 6 for text in chart.labels
               for line in canvas.font.lines(text, SMALL, max(slot - 6, 1), 2)) or any(
        line.endswith("…") for text in chart.labels for line in canvas.font.lines(text, SMALL, slot - 6, 2))


def row_height(chart: Chart) -> float:
    """What each name of a chart of lying bars takes."""
    lanes = 1 if chart.form == "stacked" else len(chart.beside()[0])
    return min(ROW if lanes == 1 else lanes * (max(8.0, min(BAR, 40.0 / lanes)) + GAP) + 10,
               MOST_HEIGHT / len(chart.labels))


def _bars(canvas: Canvas) -> None:
    """Bars lying down, names on their left, each with its value at its end."""
    chart, font = canvas.chart, canvas.font
    stacked = chart.form == "stacked"
    left = min(max(font.width(text, TEXT) for text in chart.labels) + 8, canvas.width * 0.36)
    totals = [sum(s.values[i] or 0 for s in chart.series) for i in range(len(chart.labels))]
    drawn = totals if stacked else [v for s in chart.series for v in s.values if v is not None]
    right = max(font.width(canvas.figure(v), TEXT) for v in drawn) + 8
    below = right if min(drawn) < 0 else 0.0
    span = axis(drawn, left + below, canvas.width - left - below - right, zero=True)
    span.low, span.high = min(0.0, *drawn), max(0.0, *drawn)
    zero = span.at(0)
    beside = chart.beside()
    lanes = 1 if stacked else len(beside[0])
    row = row_height(chart)
    thick = min(BAR, (row - 6) / lanes - (GAP if lanes > 1 else 0))
    top = canvas.y
    for i, label in enumerate(chart.labels):
        middle = canvas.y - row / 2
        canvas.text(left - 8, middle - TEXT * 0.35, font.cut(label, TEXT, left - 8), TEXT, INK, "end")
        if stacked:
            x = zero
            parts = [(s, s.values[i] or 0) for s in chart.series if s.values[i]]
            for n, (series, value) in enumerate(parts):
                wide, last = span.at(value) - zero, n == len(parts) - 1
                canvas.bar(x, middle - thick / 2, max(wide - (0 if last else GAP), 0.5), thick, canvas.color(series),
                           "right" if last else "none")
                x += wide
            canvas.text(span.at(totals[i]) + 5, middle - TEXT * 0.35, canvas.shown(totals[i], chart.unit))
        else:
            for n, series in enumerate(beside[i]):
                y = middle + (lanes * (thick + GAP) - GAP) / 2 - thick - n * (thick + GAP)
                _bar_lying(canvas, series, series.values[i], zero, span, y, thick)
        canvas.y -= row
    canvas.line(zero, top, zero, canvas.y, REST)


def _bar_lying(canvas: Canvas, series: Series, value: float | None, zero: float, span: Axis, y: float,
               thick: float) -> None:
    size = TEXT if thick >= 12 else SMALL - 0.5
    middle = y + thick / 2 - size * 0.35
    if value is None:
        canvas.text(zero + 5, middle, canvas.shown(None, None), size, MUTED)
        return
    end = span.at(value)
    if value:
        canvas.bar(min(zero, end), y, abs(end - zero), thick, canvas.color(series, value),
                   "right" if value > 0 else "left")
    canvas.text(end + (5 if value >= 0 else -5), middle, canvas.figure(value), size, SOFT,
                "start" if value >= 0 else "end")


def _frame(canvas: Canvas, values: list[float], *, zero: bool) -> tuple[Axis, float]:
    """The upright axis: its grid, the figures beside it, and where the plot starts across."""
    chart = canvas.chart
    canvas.text(0, canvas.y, chart.value_name, SMALL, MUTED)
    canvas.y -= 8
    base = canvas.y - PLOT_HEIGHT
    up = axis(values, base, PLOT_HEIGHT - 8, zero=zero, whole=_whole(chart))
    ticks = {t: canvas.tick(t, chart.unit) for t in up.ticks}
    if len(set(ticks.values())) < len(ticks):
        ticks = {t: canvas.shown(t, chart.unit) for t in up.ticks}
    left = max(canvas.font.width(text, SMALL) for text in ticks.values()) + 8
    for value, text in ticks.items():
        canvas.line(left, up.at(value), canvas.width, up.at(value), REST if abs(value) < up.step / 1e6 else GRID)
        canvas.text(left - 6, up.at(value) - SMALL * 0.35, text, SMALL, MUTED, "end")
    canvas.y = base
    return up, left


def _names_below(canvas: Canvas, places: list[float], slot: float, right: float) -> None:
    """Names under their marks: on two lines where they need it, and only as many of a run of periods as have room."""
    chart, font = canvas.chart, canvas.font
    y = canvas.y - 13
    if chart.positions is None and chart.form != "line":
        lines = [font.lines(text, SMALL, slot - 6, 2) for text in chart.labels]
        for x, text in zip(places, lines, strict=True):
            for n, line in enumerate(text):
                canvas.text(x, y - n * 11, line, SMALL, SOFT, "middle")
        canvas.y = y - (max(map(len, lines)) - 1) * 11 - 6
        return
    widest = max(font.width(text, SMALL) for text in chart.labels) + 12
    every = max(1, math.ceil(widest / max(slot, 0.1)))
    for n in range(0, len(places), every):
        half = font.width(chart.labels[n], SMALL) / 2
        canvas.text(min(max(places[n], half), right - half), y, chart.labels[n], SMALL, SOFT, "middle")
    canvas.y = y - 6


def _upright(canvas: Canvas) -> None:
    """Columns, stacks of them, and lines."""
    chart = canvas.chart
    count = len(chart.labels)
    totals = [sum(s.values[i] or 0 for s in chart.series) for i in range(count)]
    drawn = totals if chart.form == "stacked" else [v for s in chart.series for v in s.values if v is not None]
    up, left = _frame(canvas, drawn, zero=chart.form != "line")
    right = canvas.width
    if chart.form == "line":
        _lines(canvas, up, left, right)
        return
    slot = (right - left) / count
    beside = chart.beside()
    lanes = 1 if chart.form == "stacked" else len(beside[0])
    thick = min(24.0, (slot * 0.76 - GAP * (lanes - 1)) / lanes)
    places = [left + slot * (i + 0.5) for i in range(count)]
    for i, x in enumerate(places):
        if chart.form == "stacked":
            y = up.at(0)
            parts = [(s, s.values[i] or 0) for s in chart.series if s.values[i]]
            for n, (series, value) in enumerate(parts):
                tall, last = up.at(value) - up.at(0), n == len(parts) - 1
                canvas.bar(x - thick / 2, y, thick, max(tall - (0 if last else GAP), 0.5), canvas.color(series),
                           "up" if last else "none")
                y += tall
            _cap(canvas, x, y, totals[i], slot)
            continue
        for n, series in enumerate(beside[i]):
            start = x - (lanes * (thick + GAP) - GAP) / 2 + n * (thick + GAP)
            if (one := series.values[i]) is None:
                continue
            end, zero = up.at(one), up.at(0)
            if one:
                canvas.bar(start, min(zero, end), thick, abs(end - zero), canvas.color(series, one),
                           "up" if one > 0 else "down")
            _cap(canvas, start + thick / 2, end if one >= 0 else end - SMALL - 6, one,
                 slot if lanes == 1 else thick + GAP)
    canvas.line(left, up.at(0), right, up.at(0), REST)
    _names_below(canvas, places, slot, right)


def _cap(canvas: Canvas, x: float, y: float, value: float, room: float) -> None:
    """A column's value above it, where every column has room for its own."""
    chart = canvas.chart
    widest = max(canvas.font.width(canvas.figure(v, short=True), SMALL)
                 for s in chart.series for v in s.values if v is not None)
    if widest <= room - 4:
        canvas.over_grid(x, y + 4, canvas.figure(value, short=True), "middle")


def _lines(canvas: Canvas, up: Axis, left: float, right: float) -> None:
    chart, font = canvas.chart, canvas.font
    count = len(chart.labels)
    ends = {s.name: next(((i, v) for i, v in reversed(list(enumerate(s.values))) if v is not None), None)
            for s in chart.series}
    texts = {name: canvas.shown(end[1], chart.unit, short=True) for name, end in ends.items() if end}
    room = max(font.width(t, SMALL) for t in texts.values()) + 12
    spots = chart.positions or [float(i) for i in range(count)]
    span = spots[-1] - spots[0] or 1.0
    places = [left + 6 + (s - spots[0]) / span * (right - left - room - 6) for s in spots]
    for series in chart.series:
        run: list[float] = []
        for x, value in [*zip(places, series.values, strict=True), (0.0, None)]:
            if value is not None:
                run += [x, up.at(value)]
                continue
            if len(run) > 2:
                canvas.shapes.append(PolyLine(run, strokeColor=HexColor(canvas.color(series)), strokeWidth=2,
                                              strokeLineCap=1, strokeLineJoin=1))
            elif run:
                _dot(canvas, run[0], run[1], canvas.color(series))
            run = []
    placed: list[float] = []
    for series in chart.series:
        if (end := ends[series.name]) is None:
            continue
        x, y = places[end[0]], up.at(end[1])
        _dot(canvas, x, y, canvas.color(series))
        if all(abs(y - other) >= SMALL + 2 for other in placed):
            canvas.text(x + 8, y - SMALL * 0.35, texts[series.name], SMALL, INK)
            placed.append(y)
    gaps = [b - a for a, b in pairwise(places)]
    _names_below(canvas, places, sum(gaps) / len(gaps), right)


def _dot(canvas: Canvas, x: float, y: float, color: str) -> None:
    canvas.shapes.append(Circle(x, y, 4.5, fillColor=HexColor(color), strokeColor=HexColor(SURFACE), strokeWidth=1.5))


def _scatter(canvas: Canvas) -> None:
    chart, font = canvas.chart, canvas.font
    right = canvas.width
    up, left = _frame(canvas, [v for s in chart.series for v in s.values if v is not None], zero=False)
    across = axis([v for s in chart.series for v in s.across], left + 8, right - left - 24, zero=False)
    for tick in across.ticks:
        canvas.text(across.at(tick), canvas.y - 13, canvas.tick(tick, chart.across_unit), SMALL, MUTED, "middle")
    canvas.y -= 28
    canvas.text(right, canvas.y, chart.across_name, SMALL, MUTED, "end")
    canvas.y -= 4
    points = [(across.at(x), up.at(y), name, series) for series in chart.series
              for x, y, name in zip(series.across, series.values, series.names, strict=True) if y is not None]
    boxes = [(x - 5, y - 5, x + 5, y + 5) for x, y, _, _ in points]
    for x, y, whole, _ in points if len(points) <= MOST_NAMED_POINTS else ():
        name = font.cut(whole, SMALL, 110)
        wide = font.width(name, SMALL)
        for at in (x + 7, x - 7 - wide):
            box = (at, y - SMALL / 2, at + wide, y + SMALL / 2)
            if box[0] >= left and box[2] <= right and not any(
                    box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in boxes):
                canvas.over_grid(at, y - SMALL * 0.35, name)
                boxes.append(box)
                break
    for x, y, _, series in points:
        _dot(canvas, x, y, canvas.color(series))


def _share(canvas: Canvas) -> None:
    """One bar in parts, and below it each part's name, figure and share."""
    chart, font = canvas.chart, canvas.font
    parts = [(s, s.values[0] or 0) for s in chart.series]
    whole = sum(v for _, v in parts)
    percents = split(chart.unit)[0] == "percent"
    canvas.y -= 40
    x, room = 0.0, canvas.width - GAP * (len(parts) - 1)
    for series, value in parts:
        wide = value / whole * room
        canvas.shapes.append(Rect(x, canvas.y, max(wide, 0.5), 26, rx=min(3, wide / 2), ry=min(3, wide / 2),
                                  fillColor=HexColor(canvas.color(series)), strokeColor=None))
        x += wide + GAP
    canvas.y -= 8
    figures = max(font.width(canvas.shown(v, chart.unit), TEXT) for _, v in parts)
    for series, value in parts:
        canvas.y -= 18
        canvas.shapes.append(Rect(0, canvas.y, 9, 9, rx=2, ry=2, fillColor=HexColor(canvas.color(series)),
                                  strokeColor=None))
        name = font.cut(series.name, TEXT, canvas.width * 0.5)
        canvas.text(14, canvas.y + 1, name, TEXT, INK)
        column = canvas.width * 0.55 + figures
        canvas.text(column, canvas.y + 1, canvas.shown(value, chart.unit), TEXT, INK, "end")
        if not percents:
            canvas.text(column + 60, canvas.y + 1, canvas.shown(value / whole * 100, "percent"), TEXT, SOFT, "end")
    canvas.y -= 4


def in_words(shown_as: Drawn, material: Material) -> str:
    """The picture for who can't see it: its form, title and first values or links."""
    said, most = (sketch.links(shown_as), sketch.SHOWN) if isinstance(shown_as, Diagram) else \
        (_values(shown_as, material), WORDS_FOR)
    around = {"kind": material.say(KINDS[shown_as.form]), "title": shown_as.title, "said": "; ".join(said[:most])}
    left = len(said) - most
    return material.say(TOLD_IN_PART, **around, more=left) if left > 0 else material.say(TOLD, **around)


def _values(chart: Chart, material: Material) -> list[str]:
    return [f"{name}{f', {s.name}' if len(chart.series) > 1 and chart.form != 'share' else ''}: "
            f"{material.number(value, chart.unit)}" for s in chart.series
            for name, value in zip([s.name] if chart.form == "share" else s.names or chart.labels, s.values,
                                   strict=True)]


def svg(drawing: Drawing, font: Font, title: str, words: str) -> bytes:
    """The drawing as SVG, in the same font where the reader has it."""
    text = renderSVG.drawToString(with_marks(drawing, file_of))
    text = text if isinstance(text, str) else text.decode()
    for name, weight in ((font.bold, "bold"), (font.regular, "normal")):
        text = text.replace(f"font-family: {name};", f"font-family: '{font.family}', Arial, Helvetica, sans-serif; "
                                                     f"font-weight: {weight};")
    head = f"<title>{escape(title)}</title><desc>{escape(words)}</desc>"
    text = re.sub(r"<title>.*?</title>\s*(<desc>.*?</desc>)?", lambda _: head, text, count=1, flags=re.DOTALL)
    return text.encode()


def framed(drawing: Drawing, margin: float = 16.0) -> Drawing:
    """The drawing with room around it, for a picture that stands alone."""
    out = Drawing(drawing.width + 2 * margin, drawing.height + 2 * margin)
    out.add(Rect(0, 0, out.width, out.height, fillColor=HexColor(SURFACE), strokeColor=None))
    out.add(Group(*drawing.contents, transform=mmult(translate(margin, margin), drawing.transform)))
    return out


def png(drawing: Drawing, scale: float = 2.5) -> bytes:
    """The drawing as a picture on white."""
    document = pdfium.PdfDocument(renderPDF.drawToString(with_pictures(drawing, file_of)))
    try:
        image = document[0].render(scale=scale).to_pil()
    finally:
        document.close()
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()
