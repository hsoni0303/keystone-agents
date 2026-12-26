"""What charts and diagrams are drawn with: an axis with round steps, and a drawing filled from the top. Thin marks,
hairline grid, text in ink and never in a series' colour."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from reportlab.graphics.shapes import Drawing, Line, Path, Rect, String
from reportlab.lib.colors import HexColor

from keystone.artifacts.charts import Chart, Series
from keystone.artifacts.config import Theme
from keystone.artifacts.fonts import Font
from keystone.artifacts.scripts import from_the_right

INK, SOFT, MUTED, GRID, SURFACE, REST = "#0b0b0b", "#52514e", "#73726d", "#e4e3df", "#ffffff", "#a9a8a2"
TITLE, TEXT, SMALL = 13.0, 9.5, 8.5
BAR, ROW, GAP, ROUND = 18.0, 26.0, 2.0, 3.0
WIDTH = 500.0
PLOT_HEIGHT = 210.0
MOST_HEIGHT = 540.0
"""Of the bars of one chart: more of them are drawn closer together."""
MOST_NAMED_POINTS = 25
MOST_LINES = 5
"""Of a remark: what is to be known about the data is not cut short for its length."""
WORDS_FOR = 30
"""Values told in a chart's description."""

Shown = Callable[..., str]
"""`Material.number`: a figure as readers see it."""


@dataclass
class Axis:
    low: float
    high: float
    step: float
    start: float
    length: float

    def at(self, value: float) -> float:
        return self.start + (value - self.low) / (self.high - self.low) * self.length

    @property
    def ticks(self) -> list[float]:
        return [self.low + n * self.step for n in range(round((self.high - self.low) / self.step) + 1)]


def axis(values: list[float], start: float, length: float, *, zero: bool, aim: int = 5, whole: bool = False) -> Axis:
    """An axis with round steps around the values, from zero where marks have a length."""
    low, high = min(values), max(values)
    if zero or 0 <= low <= high * 0.5:
        low, high = min(low, 0.0), max(high, 0.0)
    if low == high:
        low, high = low - (abs(low) or 1) * 0.5, high + (abs(high) or 1) * 0.5
    rough = (high - low) / aim
    power = 10.0 ** math.floor(math.log10(rough))
    step = next(power * m for m in (1, 2, 2.5, 5, 10) if power * m >= rough * 0.999)
    if whole:
        step = max(1.0, float(math.ceil(step)))
    return Axis(math.floor(low / step + 1e-9) * step, math.ceil(high / step - 1e-9) * step, step, start, length)


class Titled(Protocol):
    @property
    def title(self) -> str: ...
    @property
    def note(self) -> str | None: ...
    @property
    def remarks(self) -> list[str]: ...


class Sheet:
    """A drawing filled from the top: the title first, then what is shown, then the remarks."""

    def __init__(self, about: Titled, theme: Theme, font: Font, width: float) -> None:
        self.about, self.theme, self.font, self.width = about, theme, font, width
        self.shapes: list[object] = []
        self.y = 0.0

    def text(self, x: float, y: float, text: str, size: float = TEXT, color: str = SOFT, anchor: str = "start",
             bold: bool = False) -> None:
        self.shapes.append(String(x, y, text, fontName=self.font.bold if bold else self.font.regular, fontSize=size,
                                  fillColor=HexColor(color), textAnchor=anchor))

    def paragraph(self, text: str, size: float, color: str, most: int, *, bold: bool = False) -> None:
        x, anchor = (self.width, "end") if from_the_right(text) else (0.0, "start")
        for line in self.font.lines(text, size, self.width, most, bold=bold):
            self.y -= size * 1.3
            self.text(x, self.y + size * 0.3, line, size, color, anchor, bold=bold)

    def head(self) -> None:
        self.paragraph(self.about.title, TITLE, INK, 3, bold=True)
        if self.about.note:
            self.y -= 2
            self.paragraph(self.about.note, TEXT, SOFT, 3)

    def finish(self) -> Drawing:
        for remark in self.about.remarks:
            self.y -= 3
            self.paragraph(remark, SMALL, MUTED, MOST_LINES)
        height = -self.y + 4
        drawing = Drawing(self.width, height)
        for shape in self.shapes:
            drawing.add(shape)
        drawing.shift(0, height)
        return drawing


class Canvas(Sheet):
    """What a chart is drawn on: its legend stands between the title and the plot."""

    def __init__(self, chart: Chart, theme: Theme, font: Font, shown: Shown, width: float) -> None:
        super().__init__(chart, theme, font, width)
        self.chart, self.shown = chart, shown

    def color(self, series: Series, value: float = 0) -> str:
        if self.chart.signed and value:
            return self.theme.gain if value > 0 else self.theme.loss
        return REST if series.color is None else self.theme.palette[series.color % len(self.theme.palette)]

    def figure(self, value: float, *, short: bool = False) -> str:
        """What stands at a bar."""
        said = self.shown(value, self.chart.unit, short=short)
        return f"+{said}" if self.chart.signed and value > 0 else said

    def over_grid(self, x: float, y: float, text: str, anchor: str = "start") -> None:
        """A small text in the plot, on a patch of the surface so that no grid line runs through it."""
        wide = self.font.width(text, SMALL) + 4
        self.shapes.append(Rect(x - (wide / 2 if anchor == "middle" else 2), y - 2, wide, SMALL + 1,
                                fillColor=HexColor(SURFACE), strokeColor=None))
        self.text(x, y, text, SMALL, SOFT, anchor)

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str = GRID, width: float = 0.75) -> None:
        self.shapes.append(Line(x1, y1, x2, y2, strokeColor=HexColor(color), strokeWidth=width))

    def bar(self, x: float, y: float, width: float, height: float, color: str, end: str) -> None:
        """A bar rounded at its data end (`right`, `left`, `up`, `down`) and square where it starts; `none`: square."""
        r = min(ROUND, width / 2, height / 2) if end != "none" else 0.0
        if r <= 0.2:
            self.shapes.append(Rect(x, y, max(width, 0.5), max(height, 0.5), fillColor=HexColor(color),
                                    strokeColor=None))
            return
        path = Path(fillColor=HexColor(color), strokeColor=None)
        corners = [(x, y, "left", "down"), (x + width, y, "right", "down"), (x + width, y + height, "right", "up"),
                   (x, y + height, "left", "up")]
        k = 0.4477 * r
        for n, (cx, cy, side, level) in enumerate(corners):
            dx, dy = (1 if side == "left" else -1), (1 if level == "down" else -1)
            if end not in (side, level):
                (path.moveTo if n == 0 else path.lineTo)(cx, cy)
                continue
            before, after = ((cx, cy + dy * r), (cx + dx * r, cy)) if n % 2 == 0 else ((cx + dx * r, cy),
                                                                                       (cx, cy + dy * r))
            first, second = ((cx, cy + dy * k), (cx + dx * k, cy)) if n % 2 == 0 else ((cx + dx * k, cy),
                                                                                       (cx, cy + dy * k))
            (path.moveTo if n == 0 else path.lineTo)(*before)
            path.curveTo(*first, *second, *after)
        path.closePath()
        self.shapes.append(path)

    def legend(self) -> None:
        if len(self.chart.series) < 2:
            return
        x, self.y = 0.0, self.y - 18
        for series in self.chart.series:
            name = self.font.cut(series.name, TEXT, self.width * 0.4)
            needs = 14 + self.font.width(name, TEXT) + 16
            if x and x + needs - 16 > self.width:
                x, self.y = 0.0, self.y - 15
            self.shapes.append(Rect(x, self.y, 9, 9, rx=2, ry=2, fillColor=HexColor(self.color(series)),
                                    strokeColor=None))
            self.text(x + 14, self.y + 1, name)
            x += needs

    def tick(self, value: float, unit: str | None) -> str:
        return self.shown(value, unit, short=True)
