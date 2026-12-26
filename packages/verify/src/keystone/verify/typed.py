"""Numbers typed into an expression or into code. A result can be traced to where its inputs came from; a number typed
into the working must have a source too: a plain constant (100), one the person wrote, one the project wrote in its
agent's prompt ("take off 15 minutes"), or one that stands in a passage named by `quoted_from` ("up to 750 euros a
year" in a handbook)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Annotated, Any

from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.references import bare, resolve, strings, unresolved_reason
from keystone.core.run import RunContext
from keystone.core.state import person_words, project_words
from keystone.verify.figures import cited_item
from keystone.verify.numbers import given_numbers, is_time

DEFAULT_CONSTANTS = (0, 1, 2, 100, 1000, 1_000_000)
Quoted = Annotated[str | list[str] | None, Field(description=(
    "leave it out, unless a number you typed is neither the person's own nor in the data: then the held passage it "
    "stands in, such as {f1.passages[2]}; a list of them for numbers from several"))]


_IN_BRACES = re.compile(r"\{[^{}]+\}")


def passages(quoted_from: Quoted) -> list[str]:
    """The passages named, also where a model writes its list as one text."""
    if isinstance(quoted_from, str):
        quoted_from = _IN_BRACES.findall(quoted_from) or [quoted_from]
    return [bare(q) for q in quoted_from or []]


def allowed_numbers(ctx: RunContext, messages: Iterable[Any], constants: Sequence[float], quoted_from: Quoted
                    ) -> set[float]:
    """The numbers this call may type."""
    allowed = {float(c) for c in constants}
    for text in (*person_words(ctx, messages), *project_words(ctx)):
        allowed |= given_numbers(text, ctx.display)
    for ref in passages(quoted_from):
        found = resolve(ref, ctx.results)
        if found is None:
            raise KeystoneError(unresolved_reason(ref, ctx.results))
        if not found.result.is_source:
            raise KeystoneError(f"{{{ref}}} was made by code a model wrote: it is no source for a number")
        for text in strings(cited_item(found.result.value, found.path)):
            if not is_time(text):  # 15:45 is no 15 and no 45: it is cited itself
                allowed |= given_numbers(text, ctx.display)
    return allowed
