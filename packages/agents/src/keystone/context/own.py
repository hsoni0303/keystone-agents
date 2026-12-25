"""Whether a line an agent writes down is what the person said."""

from __future__ import annotations

from keystone.context.ranking import words
from keystone.core.run import RunContext
from keystone.core.state import person_words

OWN_SHARE = 0.8
"""Of the words of a line, how many the person must have said themselves for it to be theirs."""


def own_words(ctx: RunContext, text: str) -> bool:
    said, wanted = {w for t in person_words(ctx) for w in words(t)}, set(words(text))
    return bool(wanted) and len(wanted & said) >= OWN_SHARE * len(wanted)
