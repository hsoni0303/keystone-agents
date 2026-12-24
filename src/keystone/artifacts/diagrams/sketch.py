"""Draws a `Diagram`: boxes in a light tint of the project's colour, thin lines with round corners, all text in ink."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise
from typing import Any

from reportlab.graphics.shapes import Drawing, Ellipse, Group, Path, Polygon, Rect, String
from reportlab.lib.colors import Color, HexColor

from keystone.artifacts.canvas import GRID, INK, MUTED, REST, SOFT, SURFACE, TITLE, Sheet
from keystone.artifacts.config import Theme
from keystone.artifacts.diagrams import geometry
from keystone.artifacts.diagrams.diagram import Box, Diagram
from keystone.artifacts.diagrams.fit import LID, PAGE, Fitted, Room, fitted
from keystone.artifacts.diagrams.geometry import Point
from keystone.artifacts.diagrams.words import LEADING, Words
from keystone.artifacts.fonts import Font

FRAME = "#f7f6f3"
CORNER, ROUND, HEAD, LINE = 6.0, 5.0, 6.5, 1.1
BELOW_TITLE, NARROWEST = 14.0, 420.0
LENIENT = 0.85
"""A draft is checked with a font of this machine; with the project's own it may come out a little smaller."""
SHOWN = 40
"""Links told in a diagram's description."""


def draw(diagram: Diagram, theme: Theme, font: Font, width: float | None = None, room: Room = PAGE) -> Drawing:
    """The diagram as a drawing of this width, or as wide as it needs. Raises when it can't be read in the room."""
    made = fitted(diagram, theme, replace(room, least=room.least * LENIENT), font)
    wide = made.placed.width * made.scale
    title = min(font.width(diagram.title, TITLE, bold=True), room.width)
    sheet = Sheet(diagram, theme, font, width or max(wide, min(title, NARROWEST)))
    sheet.head()
    sheet.y -= BELOW_TITLE
    group = Group(*_Pen(diagram, made, theme, font).shapes())
    group.transform = (made.scale, 0, 0, made.scale, (sheet.width - wide) / 2, sheet.y)
    sheet.shapes.append(group)
    sheet.y -= made.placed.height * made.scale + 6
    return sheet.finish()


def tint(color: str, share: float) -> str:
    """The colour with white: 0 is white, 1 the colour itself."""
    parts = (round(255 - (255 - int(color[n:n + 2], 16)) * share) for n in (1, 3, 5))
    return "#" + "".join(f"{part:02x}" for part in parts)


def ink_on(color: str) -> str:
    """White or ink, whichever is read better on the colour (contrast as WCAG 2 measures it)."""
    def light(one: str) -> float:
        parts = [int(one[n:n + 2], 16) / 255 for n in (1, 3, 5)]
        linear = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    return SURFACE if 1.05 / (light(color) + 0.05) >= (light(color) + 0.05) / (light(INK) + 0.05) else INK


class _Pen:
    """Shapes from a layout: y runs up in a drawing and down in the layout, so it is turned here."""

    def __init__(self, diagram: Diagram, made: Fitted, theme: Theme, font: Font) -> None:
        self.diagram, self.made, self.theme, self.font = diagram, made, theme, font
        self.drawn: list[Any] = []
        senders = sorted({link.start for link in diagram.links}) if diagram.form == "amounts" else []
        self.colors = {n: theme.palette[i % len(theme.palette)] for i, n in enumerate(senders)}

    def shapes(self) -> list[Any]:
        placed = self.made.placed
        for frame, title, name in zip(placed.groups, placed.titles, self.made.titles, strict=True):
            self._rect(frame, FRAME, GRID, CORNER)
            self._words([name], title, SOFT, middle=False)
        for (x, top), (_, bottom) in placed.rails:
            self._path([(x, top), (x, bottom)], REST, 0.75, dashes=[2.5, 2.5])
        for n, link in enumerate(self.diagram.links):
            if self.diagram.form == "amounts":
                self._band(placed.paths[n], self.made.thick[n], self.colors[link.start])
            else:
                self._line(placed.paths[n], link.dashed, self.diagram.form != "tree")
        for label, words in zip(placed.labels, self.made.labels, strict=True):
            if label and words:
                self._label(label, words)
        for n, box in enumerate(self.diagram.boxes):
            for where in (placed.nodes[n], *placed.feet[n:n + 1]):
                self._box(box, where, n)
        return self.drawn

    def _rect(self, r: geometry.Rect, fill: str, line: str | None, corner: float = 0.0, width: float = 0.75) -> None:
        self.drawn.append(Rect(r.x, -r.bottom, r.width, r.height, rx=corner, ry=corner, fillColor=HexColor(fill),
                               strokeColor=HexColor(line) if line else None, strokeWidth=width))

    def _words(self, parts: Sequence[Words | None], r: geometry.Rect, color: str, *, middle: bool = True) -> None:
        """Texts below each other in the middle of a box; what is after the first is lighter."""
        there = [words for words in parts if words]
        y = r.middle[1] - sum(words.height for words in there) / 2
        x, anchor = (r.middle[0], "middle") if middle else (r.right, "end") if self.made.from_right else (r.x, "start")
        for n, words in enumerate(there):
            shade = color if n == 0 or color == SURFACE else SOFT
            for line in words.lines:
                y += words.size * LEADING
                self.drawn.append(String(x, -y + words.size * (LEADING - 1) * 1.25, line, textAnchor=anchor,
                                         fontName=self.font.bold if words.bold else self.font.regular,
                                         fontSize=words.size, fillColor=HexColor(shade)))

    def _label(self, r: geometry.Rect, words: Words) -> None:
        """What stands on a line stands on a patch of what is behind it, so that the line does not run through it."""
        if self.diagram.form != "amounts":
            inside = any(frame.meets(r) for frame in self.made.placed.groups)
            self._rect(geometry.Rect(r.x - 3, r.y - 1, r.width + 6, r.height + 2), FRAME if inside else SURFACE, None)
        self._words([words], r, INK)

    def _box(self, box: Box, r: geometry.Rect, n: int) -> None:
        accent = self.theme.accent if self.diagram.form != "amounts" else self.colors.get(n, MUTED)
        fill, line, text = tint(accent, 0.09), tint(accent, 0.55), INK
        inner = r
        if box.shape == "decision":
            x, y = r.middle
            self.drawn.append(Polygon([x, -r.y, r.right, -y, x, -r.bottom, r.x, -y], fillColor=HexColor(SURFACE),
                                      strokeColor=HexColor(accent), strokeWidth=1.1, strokeLineJoin=1))
        elif box.shape == "end":
            self._rect(r, accent, None, min(r.height / 2, 16.0))
            text = ink_on(accent)
        elif box.shape == "store":
            inner = geometry.Rect(r.x, r.y + LID, r.width, r.height - LID)
            self._store(r, fill, line)
        else:
            self._rect(r, fill, line, CORNER, 0.9)
        self._words([self.made.texts[n], self.made.details[n]], inner, text)

    def _store(self, r: geometry.Rect, fill: str, line: str) -> None:
        """A drum: what is kept has always been drawn as one."""
        k, half, lid = 0.5523, r.width / 2, LID / 2 + 1
        x, top, bottom = r.middle[0], -r.y - lid, -r.bottom + lid
        style = {"fillColor": HexColor(fill), "strokeColor": HexColor(line), "strokeWidth": 0.9}
        body = Path(**style)
        body.moveTo(r.x, top)
        body.lineTo(r.x, bottom)
        body.curveTo(r.x, bottom - k * lid, x - k * half, bottom - lid, x, bottom - lid)
        body.curveTo(x + k * half, bottom - lid, r.right, bottom - k * lid, r.right, bottom)
        body.lineTo(r.right, top)
        body.closePath()
        self.drawn += [body, Ellipse(x, top, half, lid, **style)]

    def _path(self, points: list[Point], color: str, width: float, dashes: list[float] | None = None) -> None:
        """A line through the points, its corners rounded as far as there is room."""
        path = Path(fillColor=None, strokeColor=HexColor(color), strokeWidth=width, strokeLineJoin=1,
                    strokeDashArray=dashes)
        path.moveTo(points[0][0], -points[0][1])
        for before, (x, y), after in zip(points, points[1:], points[2:], strict=False):
            r = min(ROUND, _length(before, (x, y)) / 2, _length((x, y), after) / 2)
            (ax, ay), (bx, by) = _towards((x, y), before, r), _towards((x, y), after, r)
            path.lineTo(ax, -ay)
            path.curveTo((ax + 2 * x) / 3, -(ay + 2 * y) / 3, (bx + 2 * x) / 3, -(by + 2 * y) / 3, bx, -by)
        path.lineTo(points[-1][0], -points[-1][1])
        self.drawn.append(path)

    def _line(self, points: list[Point], dashed: bool, arrow: bool) -> None:
        dashes = [4.0, 3.0] if dashed else None
        if not arrow:
            self._path(points, MUTED, LINE, dashes)
            return
        end, before = points[-1], points[-2]
        neck = _towards(end, before, HEAD)
        self._path([*points[:-1], _towards(end, before, HEAD - 1)], MUTED, LINE, dashes)
        dx, dy = (end[1] - neck[1]) * 0.45, (neck[0] - end[0]) * 0.45
        self.drawn.append(Polygon([end[0], -end[1], neck[0] + dx, -(neck[1] + dy), neck[0] - dx, -(neck[1] - dy)],
                                  fillColor=HexColor(MUTED), strokeColor=None))

    def _band(self, points: list[Point], thick: float, color: str) -> None:
        """A line as wide as its figure, level where it leaves and arrives and bent between."""
        red, green, blue = HexColor(color).rgb()
        path = Path(fillColor=Color(red, green, blue, alpha=0.3), strokeColor=None)
        path.moveTo(points[0][0], -points[0][1] + thick / 2)
        for side, way in ((1, points), (-1, points[::-1])):
            if side < 0:
                path.lineTo(way[0][0], -way[0][1] - thick / 2)
            for (x, y), (to, end) in pairwise(way):
                up, half = side * thick / 2, (x + to) / 2
                if abs(y - end) < 0.01:
                    path.lineTo(to, -end + up)
                else:
                    path.curveTo(half, -y + up, half, -end + up, to, -end + up)
        path.closePath()
        self.drawn.append(path)


def _length(a: Point, b: Point) -> float:
    return float(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5)


def _towards(a: Point, b: Point, far: float) -> Point:
    """The point so far from `a` on the way to `b`."""
    share = far / (_length(a, b) or 1.0)
    return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share


def links(diagram: Diagram) -> list[str]:
    """What is joined to what, for who can't see it."""
    def name(n: int) -> str:
        box = diagram.boxes[n]
        return f"{box.text} ({box.detail})" if box.detail else box.text

    return [f"{name(link.start)} → {name(link.end)}{f': {link.text}' if link.text else ''}" for link in diagram.links]
