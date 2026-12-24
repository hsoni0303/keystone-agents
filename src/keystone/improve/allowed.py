"""What may stand in a lesson. It becomes part of an agent's instructions for good, so it holds nothing that was read
somewhere: a text from outside could plant an order that way, and an answer that is learned by heart helps nobody."""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cached_property

from keystone.core.addresses import addresses_in
from keystone.core.connectors import mail_addresses
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.verify.numbers import days_pattern, given_numbers

LONGEST = 400
"""As many characters as `lessons:` takes. The writer is asked for less, since models count badly."""
COPIED = 7
"""Words in a row that also stand in something that was read: that is a quotation."""
SMALL = 100
"""Whole numbers below this are too common to say that one is an answer."""
_WORD = re.compile(r"[^\W_]+")
_RESULT = re.compile(r"\bp\d+\b")
"""The id of a held result."""
_VALUE = re.compile(r'"((?:[^"\\\n]|\\.){2,80})"\s*(?=[,}\]])')
"""A text in JSON that is no key."""
_NAME = re.compile(r"[^\W\d_a-z]|[^\W\d_]-?\d|\d-?[^\W\d_]")


class Allowed:
    def __init__(self, known: Iterable[str], read: Iterable[str], answers: Iterable[float],
                 display: Display = DEFAULT_DISPLAY) -> None:
        """`known`: what the project itself wrote (the agent's text, its tools' descriptions), whose words are free to
        use. `read`: questions and what tools answered. `answers`: figures that are right answers of the cases."""
        self.display = display
        self.known, self.read = "\n".join(known), list(read)
        self.answers = {a for a in answers if a != int(a) or abs(a) >= SMALL} - given_numbers(self.known, display)

    @cached_property
    def _names(self) -> set[str]:
        """Values that name something, as far as writing shows it: a capital, or a code such as `ab-12`. Not a word of
        the project's own."""
        found = {v for text in self.read for v in _VALUE.findall(text) if _NAME.search(v)}
        return {v for v in found if not _stands(v, self.known)}

    @cached_property
    def _runs(self) -> set[tuple[str, ...]]:
        return {run for text in self.read for run in _in_a_row(text)} - set(_in_a_row(self.known))

    def why_not(self, lesson: str) -> str | None:
        """Why this can't be a lesson; None when it can."""
        if not lesson:
            return "it is empty"
        if len(lesson) > LONGEST:
            return f"it is longer than {LONGEST} characters"
        if addresses_in(lesson) or mail_addresses(lesson):
            return "it holds an address"
        if _RESULT.search(lesson):
            return "it names a result, whose id means something else in every chat"
        if days_pattern(self.display).search(lesson):
            return "it holds a date or a time of day"
        if named := next((n for n in sorted(self._names, key=len, reverse=True) if _stands(n, lesson)), None):
            return f"it names “{named}”, which is one record of many"
        if given_numbers(lesson, self.display) & self.answers:
            return "it holds a figure that is the answer to a question"
        if any(run in self._runs for run in _in_a_row(lesson)):
            return "it copies words that were read"
        return None


def _stands(name: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) is not None


def _in_a_row(text: str) -> list[tuple[str, ...]]:
    words = [word.casefold() for word in _WORD.findall(text)]
    return [tuple(words[i:i + COPIED]) for i in range(len(words) - COPIED + 1)]
