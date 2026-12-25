"""Figures are never remembered (G16): a remembered one would be read as today's. A number that says where a line is
drawn ("over 30 days", "the top ten") is no figure of the data, and stays."""

from __future__ import annotations

import re
from collections.abc import Callable

from keystone.context.ranking import words
from keystone.verify.numbers import TypedFigure, typed_figures

LIMIT = re.compile(
    r"\b(?:over|above|under|below|beyond|after|before|within|top|bottom|first|last|next|every|each|per|exactly|only|"
    r"(?:more|less|fewer|older|younger|longer|shorter|later|higher|lower|larger|smaller|greater|better|worse)\s+than|"
    r"at\s+(?:least|most)|up\s+to|from|between|minimum|maximum|min|max)\b[^.;]{0,25}$|[<>≤≥]\s*$", re.IGNORECASE)
"""What stands before a number that draws a line."""
LIMIT_AFTER = re.compile(r"^\s*(?:\w+\s+){0,2}(?:or\s+(?:more|less|fewer|older|over|under|above|below|longer|later)|"
                         r"and\s+(?:over|above|older|up))\b", re.IGNORECASE)
AMOUNTS = ("money", "percent", "scaled")
_NOTHING_MORE = frozenset({"about", "around", "currently", "now", "today", "roughly", "equal", "equals", "exact"})

IsMeasure = Callable[[str], bool]
"""Whether the project's data has a measure of a name."""


def _loose(text: str) -> tuple[list[TypedFigure], str]:
    """The figures in it that draw no line, and the text without any."""
    figures, rest = typed_figures(text), text
    for figure in reversed(figures):
        rest = rest[:figure.start] + " " + rest[figure.end:]
    return [f for f in figures if not LIMIT.search(text[:f.start]) and not LIMIT_AFTER.match(text[f.end:])], rest


def meaning_figure(name: str, text: str, is_measure: IsMeasure) -> str | None:
    """The figure `text` gives as what `name` is, or None."""
    loose, rest = _loose(text)
    alone = not set(words(rest)) - _NOTHING_MORE
    return loose[0].text.strip() if loose and (alone or is_measure(name)) else None


def line_figure(text: str, is_measure: IsMeasure) -> str | None:
    """The figure a line about the person states, or None: "has two children" states none of the data's."""
    loose, rest = _loose(text)
    return next((f.text.strip() for f in loose if f.kind in AMOUNTS or is_measure(rest)), None)
