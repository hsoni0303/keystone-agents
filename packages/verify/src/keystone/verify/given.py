"""What an agent may state in a text for later (a task for another chat, an item on a list): it is read where this chat
isn't, so what it states must have a source."""

from __future__ import annotations

import re
from collections.abc import Sequence
from contextlib import suppress
from typing import Any

from keystone.core.addresses import GivenAddresses, addresses_in
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED
from keystone.core.run import RunContext
from keystone.verify.numbers import written_numbers
from keystone.verify.typed import allowed_numbers

SENTENCE_END, FIGURE = re.compile(r"(?<=[.!?;])\s+|\n+"), re.compile(r"[\d{]")


def stated(ctx: RunContext, messages: Sequence[Any], text: str) -> list[str]:
    """The addresses a text names. It raises for one that neither the person nor a result gave, and for a number that
    is not the person's own."""
    given, addresses, rest = GivenAddresses(ctx, messages), addresses_in(text), text
    for address in addresses:
        given.found(address)
        rest = rest.replace(address, " ")
    if typed := sorted(written_numbers(rest, ctx.display) - allowed_numbers(ctx, messages, (), None)):
        raise KeystoneError(f"{typed[0]:g} is not the person's own number")
    return addresses


def given_along(ctx: RunContext, messages: Sequence[Any], text: str) -> tuple[str, list[str]]:
    """A text as it may go to another chat, and the addresses it names. That chat reads every figure anew: sentences
    with one that is not the person's own, or with a reference, are left out. Refused instead, models came back with
    the same date two and three times."""
    without = " ".join(s for s in SENTENCE_END.split(text) if not FIGURE.search(s))
    for part in (text, without):
        with suppress(KeystoneError):
            if not BRACED.search(part):
                return part, stated(ctx, messages, part)
    return "", []
