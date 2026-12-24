"""Scripts whose letters join, stand over each other or run from the right (Arabic, Hebrew, those of India and others).
ReportLab sets one letter after the other, which is no word in them; Pillow sets them as they are written, so they go
into a PDF as pictures of their words. An SVG keeps the text: its reader sets it."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFont, features
from reportlab.graphics.shapes import DirectDraw, Drawing, Group, String
from reportlab.lib.utils import ImageReader

JOINED = ((0x0590, 0x08FF), (0x0900, 0x0DFF), (0x0E00, 0x109F), (0x1780, 0x17FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF))
"""Hebrew to Arabic; the scripts of India; Thai, Lao, Tibetan and Burmese; Khmer; forms of Hebrew and Arabic."""
SHARP = 6.0
"""Dots of such a picture for each point: over 400 to the inch."""
MEASURED = 100
_START, _END = "\u2068", "\u2069"
"""Around text whose own first letter says from which side it is read."""


def is_joined(text: str) -> bool:
    return any(low <= ord(c) <= high for c in text if ord(c) >= JOINED[0][0] for low, high in JOINED)


def from_the_right(text: str) -> bool:
    """Whether its first letter belongs to a script that is read from right to left."""
    return next((unicodedata.bidirectional(c) in ("R", "AL") for c in text
                 if unicodedata.bidirectional(c) in ("L", "R", "AL")), False)


@lru_cache(maxsize=1)
def can_be_set() -> bool:
    """Whether Pillow has what sets such scripts (Raqm; its own packages have it)."""
    return bool(features.check("raqm"))


@lru_cache(maxsize=64)
def _face(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)


def width(text: str, path: str, size: float) -> float:
    return float(_face(path, MEASURED).getlength(text)) * size / MEASURED


class Picture(DirectDraw):  # type: ignore[misc]
    """Words as a picture, on the line and in the colour a text would have."""

    def __init__(self, text: String, path: str) -> None:
        self._text, self._path = text, path

    def drawDirectly(self, renderer: Any) -> None:
        text, size = self._text, self._text.fontSize
        face = _face(self._path, round(size * SHARP))
        wide, up, down = face.getlength(text.text), size * 1.3, size * 0.6
        edge = round(size * SHARP / 4)
        image = Image.new("RGBA", (round(wide) + 2 * edge, round((up + down) * SHARP)), (*_rgb(text.fillColor), 0))
        ImageDraw.Draw(image).text((edge, round(up * SHARP)), text.text, font=face, fill=(*_rgb(text.fillColor), 255),
                                   anchor="ls", direction="rtl" if from_the_right(text.text) else "ltr")
        renderer._canvas.drawImage(ImageReader(image), _left(text, wide / SHARP) - edge / SHARP, text.y - down,
                                   image.width / SHARP, image.height / SHARP, mask="auto")


def _rgb(color: Any) -> tuple[int, int, int]:
    red, green, blue = (round(part * 255) for part in color.rgb())
    return red, green, blue


def _left(text: String, wide: float) -> float:
    return float(text.x - {"end": wide, "middle": wide / 2}.get(text.textAnchor, 0.0))


def with_pictures(drawing: Drawing, path_of: Callable[[str], str | None]) -> Drawing:
    """The drawing for a PDF. `path_of` finds the file of a font by its name."""
    return _with(drawing, path_of, Picture)


def with_marks(drawing: Drawing, path_of: Callable[[str], str | None]) -> Drawing:
    """The drawing for an SVG: such texts begin where they begin once they are set, and say from which side."""
    def marked(text: String, path: str) -> String:
        return String(_left(text, width(text.text, path, text.fontSize)), text.y, f"{_START}{text.text}{_END}",
                      fontName=text.fontName, fontSize=text.fontSize, fillColor=text.fillColor)

    return _with(drawing, path_of, marked)


def _with(group: Group, path_of: Callable[[str], str | None], change: Callable[[String, str], Any]) -> Any:
    if not can_be_set() or not any(isinstance(s, Group) or (isinstance(s, String) and is_joined(s.text))
                                   for s in group.contents):
        return group
    made = Drawing(group.width, group.height) if isinstance(group, Drawing) else Group()
    made.transform = group.transform
    for shape in group.contents:
        if isinstance(shape, Group):
            made.add(_with(shape, path_of, change))
        elif isinstance(shape, String) and is_joined(shape.text) and (path := path_of(shape.fontName)):
            made.add(change(shape, path))
        else:
            made.add(shape)
    return made
