"""What is read aloud of a checked answer. Tables, code, pictures and addresses are for the eyes and stay on the screen;
the rest is said in sentences, with its figures as a person says them."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from keystone.core.display import AS_OF, COVERS, DEFAULT_DISPLAY, NOT_CHECKED, Display
from keystone.core.errors import require_extra
from keystone.core.sentences import sentences
from keystone.voice.figures import Figures

BLANKS = re.compile(r"[^\S\u202f\xa0]+")
"""But not the spaces that hold a figure together."""
PIECE_CHARS = 300
"""About as much as a voice is given at once: short enough to be heard soon, long enough to sound of a piece."""
OPENING = re.compile(r".{25,80}?(?:[,;:] (?!\d)|[、，；：])")
"""The first words of a sentence, up to a place where a voice pauses anyway."""
WORD = re.compile(r"\w+(?:[:.,’']\w+)*")
ADDRESS = re.compile(r"\b(?:https?://|www\.)\S*[\w/]")


@dataclass(frozen=True)
class Spoken:
    sentences: tuple[str, ...]
    more: bool
    """Something of the answer is only on the screen."""

    @property
    def text(self) -> str:
        return " ".join(self.sentences)


def _inline(token: Any) -> str:
    """The words of a line, without its marks."""
    out = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            out.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            out.append(" ")
    return "".join(out).strip()


def _titles(token: Any) -> bool:
    """A line that is bold as a whole names what stands under it."""
    inside, plain = 0, False
    for child in token.children or []:
        inside += {"strong_open": 1, "strong_close": -1}.get(child.type, 0)
        plain = plain or (not inside and child.type in ("text", "code_inline") and bool(child.content.strip()))
    return not plain


def _lines(markdown: str) -> Iterator[tuple[str, bool, bool]]:
    """Each paragraph, heading and item of a text, whether it is to be heard, and whether it is a title."""
    tokens = require_extra("markdown_it", "voice").MarkdownIt("commonmark").enable("table").parse(markdown)
    table, heading = 0, False
    for token in tokens:
        heading = token.type == "heading_open" or (heading and token.type != "heading_close")
        table += {"table_open": 1, "table_close": -1}.get(token.type, 0)
        if token.type in ("fence", "code_block", "html_block", "table_open"):
            yield "", False, False
        elif token.type == "inline" and not table:
            if (line := _inline(token)):
                yield line, True, heading or _titles(token)
            if any(child.type == "image" for child in token.children or []):
                yield "", False, False


def spoken(markdown: str, display: Display = DEFAULT_DISPLAY, language: str = "en", *, most: int | None = None
           ) -> Spoken:
    """An answer as it is read aloud, in `language`. `most`: only its first sentences, without titles, and that it is
    not fully checked where it says so."""
    under = tuple(display.say(note, "\n").partition("\n")[0] for note in (AS_OF, COVERS))
    figures, found, more, unsure = Figures(display, language), list[str](), False, ""
    lines = list(_lines(markdown))
    titles = most is None or all(title for line, _, title in lines if line)
    for line, heard, title in lines:
        if not heard or (title and not titles):
            more = True
            continue
        if line.startswith(tuple(filter(None, under))):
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


def same_said(heard: str, now: str) -> bool:
    """Whether a sentence only lost something in passing since it was heard: a word that it said twice, a number, or a
    name beside one (the month of a day). Any other word that is new or gone makes it another sentence."""
    before, after = WORD.findall(heard), [word.casefold() for word in WORD.findall(now)]
    if set(after) - {word.casefold() for word in before}:
        return False
    for at, word in enumerate(before):
        near = before[max(0, at - 1):at] + before[at + 1:at + 2]
        if word.casefold() not in after and not word[0].isdigit() and not (
                word[0].isupper() and any(one[0].isdigit() and one.casefold() not in after for one in near)):
            return False
    return True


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
