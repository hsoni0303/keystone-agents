"""Where a sentence of a text ends."""

from __future__ import annotations

import re

END = re.compile(r"(?<=[.!?…])[\"'»”)\]]*\s+(?=[^\W\da-z_]|[\"'«„“¿¡({\d])|(?<=[。！？।॥؟])\s*")
SHORT = re.compile(r"\b(?:[^\W\d_]|Dr|Mr|Mrs|Ms|Prof|St|No|Nr|vs|ca|bzw|approx|resp|usw|Sr|Sra)\.$", re.IGNORECASE)
"""A full stop that ends a short form, not a sentence."""


def sentences(text: str) -> list[str]:
    found: list[str] = []
    for part in END.split(text):
        if found and SHORT.search(found[-1]):
            found[-1] += " " + part
        elif part.strip():
            found.append(part.strip())
    return found
