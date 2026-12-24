"""What is read aloud of a checked answer. Tables, code, pictures and addresses are for the eyes and stay on the screen;
the rest is said in sentences, with its figures as a person says them."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import require_extra
from keystone.verify.render import NOT_CHECKED
from keystone.voice.figures import Figures

BLANKS = re.compile(r"[^\S\u202f\xa0]+")
"""But not the spaces that hold a figure together."""
PIECE_CHARS = 300
"""About as much as a voice is given at once: short enough to be heard soon, long enough to sound of a piece."""
OPENING = re.compile(r".{25,80}?(?:[,;:] |[、，；：])")
"""The first words of a sentence, up to a place where a voice pauses anyway."""
ADDRESS = re.compile(r"\b(?:https?://|www\.)\S*[\w/]")
END = re.compile(r"(?<=[.!?…])[\"'»”)\]]*\s+(?=[^\W\da-z_]|[\"'«„“¿¡(\d])|(?<=[。！？।॥؟])\s*")
SHORT = re.compile(r"\b(?:[^\W\d_]|Dr|Mr|Mrs|Ms|Prof|St|No|Nr|vs|ca|bzw|approx|resp|usw|Sr|Sra)\.$", re.IGNORECASE)
"""A full stop that ends a short form, not a sentence."""


@dataclass(frozen=True)
class Spoken:
    sentences: tuple[str, ...]
    more: bool
    """Something of the answer is only on the screen."""

    @property
    def text(self) -> str:
        return " ".join(self.sentences)


def sentences(text: str) -> list[str]:
    found: list[str] = []
    for part in END.split(text):
        if found and SHORT.search(found[-1]):
            found[-1] += " " + part
        elif part.strip():
            found.append(part.strip())
    return found


def _inline(token: Any) -> str:
    """The words of a line, without its marks."""
    out = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            out.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            out.append(" ")
    return "".join(out).strip()


def _lines(markdown: str) -> Iterator[tuple[str, bool]]:
    """Each paragraph, heading and item of a text, and False with it for one that is not to be heard."""
    tokens = require_extra("markdown_it", "voice").MarkdownIt("commonmark").enable("table").parse(markdown)
    table = 0
    for token in tokens:
        table += {"table_open": 1, "table_close": -1}.get(token.type, 0)
        if token.type in ("fence", "code_block", "html_block", "table_open"):
            yield "", False
        elif token.type == "inline" and not table:
            if (line := _inline(token)):
                yield line, True
            if any(child.type == "image" for child in token.children or []):
                yield "", False


def spoken(markdown: str, display: Display = DEFAULT_DISPLAY, language: str = "en", *, most: int | None = None
           ) -> Spoken:
    """An answer as it is read aloud, in `language`. `most`: only its first sentences, and that it is not fully checked
    where it says so."""
    figures, found, more, unsure = Figures(display, language), list[str](), False, ""
    for line, heard in _lines(markdown):
        if not heard:
            more = True
            continue
        said = ADDRESS.sub("", line)
        more = more or said != line
        said = figures.said(re.sub(r"\s+([.,;:!?)])", r"\1", BLANKS.sub(" ", said))).strip()
        if line.startswith(display.say(NOT_CHECKED)):
            unsure = said
        if said:
            found += sentences(said if said[-1] in ".!?…:。！？।॥؟" else said + ".")
    if most is None or len(found) <= most:
        return Spoken(tuple(found), more)
    opening = found[:most]
    return Spoken((*opening, *([unsure] if unsure and unsure not in " ".join(opening) else [])), True)


def pieces(spoken: Spoken, most: int = PIECE_CHARS, *, soon: bool = False) -> list[str]:
    """The sentences in pieces for a voice. The first is one sentence, so that something is heard soon. `soon`: or a
    part of it, where it has a comma early on: for somebody who waits."""
    whole = list(spoken.sentences)
    if soon and whole and (opening := OPENING.match(whole[0])) is not None:
        whole[:1] = [opening[0].strip(), whole[0][opening.end():]]
    found: list[str] = []
    for sentence in whole:
        for part in _parts(sentence, most):
            if len(found) > 1 and len(found[-1]) + len(part) < most:
                found[-1] += " " + part
            else:
                found.append(part)
    return found


def _parts(sentence: str, most: int) -> Iterator[str]:
    """A sentence, cut at its commas or between words where it is too long for one piece."""
    while len(sentence) > most:
        marks = max(sentence.rfind(mark, most // 3, most) for mark in (", ", "; ", ": ", "、", "，"))
        at = next((i for i in (marks, sentence.rfind(" ", 1, most)) if i > 0), most - 1)
        yield sentence[:at + 1].strip()
        sentence = sentence[at + 1:].strip()
    if sentence:
        yield sentence
