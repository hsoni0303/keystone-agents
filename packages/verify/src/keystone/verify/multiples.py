"""Words that state one figure as a multiple of another: "half", "two thirds of", "3/4 of", "three times the", "5x",
"doubled". They are no numbers to cite, and no parser of numbers reads them; whether one is true, the figures beside it
say (`shares.py`). English words only."""

from __future__ import annotations

import re
from typing import NamedTuple

_COUNTS = {word: n for n, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                                             "ten"), 1)}
_PARTS = {"third": 3, "quarter": 4, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
          "tenth": 10}
_WORDS = {"half": 0.5, "double": 2.0, "twice": 2.0, "triple": 3.0}
_CHANGES = {"halved": 0.5, "doubled": 2.0, "tripled": 3.0, "quadrupled": 4.0}
_COUNT = "|".join(_COUNTS)
MULTIPLES = re.compile(
    rf"\b(?:(?P<count>a|{_COUNT})[ -](?P<part>{'|'.join(_PARTS)})s?\s+of"
    r"|(?<!\bfirst[ -])(?<!\bsecond[ -])(?<!\blatter[ -])half(?!-(?!(?:empty|full|hour|day|year)\b)\w)"
    r"|(?<!\ba )(?<!\bthe )(?:double|triple)(?!-)"  # "a double bill"
    rf"|twice|(?P<times>\d+(?:\.\d+)?|{_COUNT})\s+times(?=\s+(?:as|the|that|those|what|this|last)\b|\s*\{{|\s{{2}})"
    rf"|(?P<fold>\d+(?:\.\d+)?|{_COUNT})[ -]?fold|(?P<x>\d+(?:\.\d+)?)\s?[x×](?!\s?\d)"
    r"|(?P<top>\d{1,2})/(?P<under>[1-9]\d?)(?!/)(?=\s+(?:of\b|[a-z]{3,}s\b))"  # "9/10 customers"
    rf"|{'|'.join(_CHANGES)})(?!\w)", re.IGNORECASE)
"""References are blanked out where numbers are looked for, so "three times {p1.loans}" ends in two spaces or more. "The
first half of the year" and "it rang three times" state no multiple."""


class Multiple(NamedTuple):
    factor: float
    changes: bool = False
    """It says how one figure became another ("doubled"), and not what a part is of a whole."""


def multiple(words: str) -> Multiple | None:
    """What words state that `MULTIPLES` has found; None for any other."""
    if (found := MULTIPLES.match(f"{words}  ")) is None:
        return None
    if found["part"]:
        return Multiple(_COUNTS.get(found["count"].lower(), 1) / _PARTS[found["part"].lower()])
    if found["top"]:
        return Multiple(int(found["top"]) / int(found["under"]))
    if by := found["fold"] or found["x"]:
        return Multiple(float(_COUNTS.get(by.lower()) or by))
    if found["times"]:
        return Multiple(float(_COUNTS.get(found["times"].lower()) or found["times"]))
    word = found.group(0).lower()
    return Multiple(_CHANGES[word], changes=True) if word in _CHANGES else Multiple(_WORDS[word])
