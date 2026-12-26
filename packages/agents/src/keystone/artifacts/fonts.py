"""The font of drawn files: the one the theme names, or the first on this machine that has every character of the
text."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import reportlab
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont

from keystone.artifacts import scripts
from keystone.artifacts.config import Theme
from keystone.core.errors import ConfigError

CANDIDATES = (("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"), ("Arial.ttf", "Arial Bold.ttf"),
              ("arial.ttf", "arialbd.ttf"), ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
              ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf"), ("FreeSans.ttf", "FreeSansBold.ttf"),
              ("NotoSansDevanagari-Regular.ttf", "NotoSansDevanagari-Bold.ttf"),
              ("NotoSansArabic-Regular.ttf", "NotoSansArabic-Bold.ttf"), ("Nirmala.ttf", "NirmalaB.ttf"),
              ("Arial Unicode.ttf", "Arial Unicode.ttf"))


def _folders() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        return [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library/Fonts"]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".local/share/fonts", home / ".fonts"]


WIDE = "\\u2e80-\\u9fff\\uf900-\\ufaff\\uff00-\\uffef\\U00020000-\\U0003ffff"
"""Chinese and Japanese characters: each as wide as it is high, and a line may end after most of them."""
_WIDE = re.compile(f"[{WIDE}]")
_PIECE = re.compile(f"\\s?(?:[{WIDE}]|[^\\s{WIDE}]+)[、。，．！？：；）」』】]*")


def pieces(text: str) -> list[str]:
    """The parts of a text between which a line may end, each with the space before it."""
    return _PIECE.findall(" ".join(text.split()))


@dataclass(frozen=True)
class Font:
    """A registered font: names for ReportLab, its family for SVG and Office files."""

    regular: str
    bold: str
    family: str
    characters: frozenset[int]

    def width(self, text: str, size: float, *, bold: bool = False) -> float:
        name = self.bold if bold else self.regular
        if scripts.is_joined(text) and scripts.can_be_set() and (path := file_of(name)):
            return scripts.width(text, path, size)
        wide = [c for c in _WIDE.findall(text) if ord(c) not in self.characters]  # another font is taken for these
        if wide:
            text = "".join(c for c in text if c not in wide)
        return float(pdfmetrics.stringWidth(text, name, size)) + len(wide) * size

    def missing(self, text: str) -> set[str]:
        return {c for c in text if ord(c) not in self.characters and not c.isspace()}

    def cut(self, text: str, size: float, width: float, *, bold: bool = False) -> str:
        """The text, ending in … where it would be wider."""
        if self.width(text, size, bold=bold) <= width:
            return text
        while text and self.width(text + "…", size, bold=bold) > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def lines(self, text: str, size: float, width: float, most: int, *, bold: bool = False) -> list[str]:
        """The text in lines no wider than `width`; what is over `most` lines is cut."""
        words, lines = pieces(text), [""]
        for at, word in enumerate(words):
            longer = f"{lines[-1]}{word}".strip()
            if not lines[-1] or self.width(longer, size, bold=bold) <= width:
                lines[-1] = longer
            elif len(lines) == most:
                lines[-1] = f"{lines[-1]}{''.join(words[at:])}"
                break
            else:
                lines.append(word.strip())
        return [self.cut(line, size, width, bold=bold) for line in lines if line]


_FILES: dict[str, str] = {}


def file_of(name: str) -> str | None:
    """The file of a font registered here."""
    return _FILES.get(name)


@lru_cache(maxsize=32)
def _registered(regular: Path, bold: Path | None) -> Font:
    name = f"keystone-{regular.stem}-{abs(hash(str(regular)))}"
    try:
        face = TTFont(name, str(regular))
        pdfmetrics.registerFont(face)
        if bold is not None:
            pdfmetrics.registerFont(TTFont(name + "-bold", str(bold)))
    except (TTFError, OSError) as exc:
        raise ConfigError(f"the font {regular} can't be used: {exc}", fix="name a TrueType (.ttf) file") from exc
    strong = name + "-bold" if bold is not None else name
    _FILES.update({name: str(regular), strong: str(bold or regular)})
    pdfmetrics.registerFontFamily(name, normal=name, bold=strong, italic=name, boldItalic=strong)
    family = face.face.familyName
    return Font(name, strong, family.decode() if isinstance(family, bytes) else str(family),
                frozenset(face.face.charToGlyph))


@lru_cache(maxsize=1)
def _installed() -> tuple[tuple[Path, Path | None], ...]:
    """The known fonts found here, best first; the one that comes with ReportLab last."""
    there = {p.name: p for folder in reversed(_folders()) if folder.is_dir() for p in folder.rglob("*.ttf")}
    found = [(there[regular], there.get(bold)) for regular, bold in CANDIDATES if regular in there]
    own = Path(reportlab.__file__).parent / "fonts"
    return (*found, (own / "Vera.ttf", own / "VeraBd.ttf"))


def font_for(texts: Iterable[str], theme: Theme) -> tuple[Font, str | None]:
    """The font to draw these texts in, and a note when it lacks some of their characters."""
    text = "".join(texts)
    if theme.font:
        choices = [_registered(Path(theme.font), Path(theme.bold_font) if theme.bold_font else None)]
    else:
        choices = [_registered(regular, bold) for regular, bold in _installed()]
    best = min(choices, key=lambda f: len(f.missing(text)))
    lost = best.missing(text)
    if not lost:
        return best, (None if not scripts.is_joined(text) or scripts.can_be_set() else
                      "letters that join each other stand apart: Pillow has no Raqm here, which sets them")
    return best, (f"the font {best.family} lacks {len(lost)} characters (such as {' '.join(sorted(lost)[:3])}): name "
                  "one that has them as artifacts.theme.font")
