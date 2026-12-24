"""Numbers as people write them in digits: "1,234.50", "1.234,50", "1 234,50" and "12,34,567". Most say by themselves
which mark parts the decimals; only "1,234" and "1.234" don't, and are read as the project writes its own."""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import lru_cache
from typing import NamedTuple

from keystone.core.display import Display

_THIN = "\u00a0\u202f'’"
"""What parts thousands and nothing else."""
_PLAIN = re.compile(r"-?\d+(?:\.\d+)?")
_LISTED = re.compile(r"[^,]+")


class Writing(NamedTuple):
    """How a project writes numbers: what parts the decimals, whether a plain space parts thousands (elsewhere "in room
    5 100 people" has two numbers), and the language of those said in words."""

    point: str = "."
    spaced: bool = False
    language: str = "en"

    @classmethod
    def of(cls, display: Display) -> Writing:
        return cls(display.decimal_sep, display.thousands_sep.isspace(), display.locale[:2].lower())


class Digits(NamedTuple):
    """One number: where it stands, and how machines write it."""

    start: int
    end: int
    raw: str


@lru_cache(maxsize=8)
def digits_pattern(writing: Writing) -> str:
    """One number, or a list written without spaces ("3,4,5"), for use inside a pattern."""
    spaces = _THIN + " " if writing.spaced else _THIN
    return rf"-?\d+(?:[.,]\d+|(?<!\d\d\d\d)[{spaces}]\d{{3}}(?!\d))*"


def read_digits(text: str, start: int, end: int, writing: Writing) -> Iterator[Digits]:
    """The numbers in what `digits_pattern` found there: several for a list, none for what is no number ("2.10.3")."""
    found = text[start:end]
    if (raw := _one(found, writing.point)) is not None:
        yield Digits(start, end, raw)
    elif "," in found:
        yield from (Digits(start + m.start(), start + m.end(), m.group(0)) for m in _LISTED.finditer(found)
                    if _PLAIN.fullmatch(m.group(0)))


def _one(found: str, point: str) -> str | None:
    bare = re.sub(r"[^\d.,-]", "", found)
    marks = re.findall(r"[.,]", bare)
    if not marks:
        return bare
    last, grouped = marks[-1], _in_groups(bare, marks[-1])
    head, _, tail = bare.rpartition(last)
    parted = f"{head.replace('.', '').replace(',', '')}.{tail}"
    if len(marks) == 1:
        if len(tail) != 3 or last == point or bare != found:
            return parted
        if not grouped and (last == "." or len(head) <= 3):  # "1234.567" as machines write it, "0,125"
            return parted
    elif marks.count(last) == 1 and _in_groups(head, marks[0]):  # "1.234,50"
        return parted
    return bare.replace(last, "") if grouped else None


def _in_groups(text: str, mark: str) -> bool:
    """Whether a mark parts thousands in it: three digits at the end, two or three between, and no nought in front."""
    return re.fullmatch(rf"-?[1-9]\d{{0,2}}(?:{re.escape(mark)}\d{{2,3}})*{re.escape(mark)}\d{{3}}", text) is not None
