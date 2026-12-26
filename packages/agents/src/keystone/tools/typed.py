"""What to say when an expression types a figure of its own (`keystone.verify.typed` has the rule)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from keystone.core.errors import KeystoneError
from keystone.core.holding import refused
from keystone.core.references import Token, path_text
from keystone.core.run import RunContext
from keystone.tools.expressions import TypedNumberError, stands_among
from keystone.verify.numbers import given_numbers, is_time
from keystone.verify.typed import Quoted, passages


def _texts(node: Any, path: list[Token]) -> Iterator[tuple[list[Token], str]]:
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict | list):
        for key, value in node.items() if isinstance(node, dict) else enumerate(node):
            yield from _texts(value, [*path, key])


def _where_written(ctx: RunContext, number: float) -> str | None:
    """The first held outside text the number stands in, as a reference."""
    for result in ctx.results.all():
        if not result.outside or not result.is_source:
            continue
        for path, text in _texts(result.value, []):
            if stands_among(number, given_numbers(text, ctx.display)):
                return f"{result.id}.{path_text(path)}"
    return None


def _time_of(ctx: RunContext, number: float) -> str | None:
    """The last held time of day the number is the hour or the minutes of."""
    return next((f"{result.id}.{path_text(path)}" for result in reversed(list(ctx.results.all()))
                 for path, text in _texts(result.value, [])
                 if is_time(text) and stands_among(number, given_numbers(text, ctx.display))), None)


def cannot(what: str, exc: KeystoneError, ctx: RunContext, quoted_from: Quoted = None) -> tuple[str, dict[str, Any]]:
    """The refusal for an expression that can't run; for a typed number, how to use it properly."""
    fix = exc.fix or ""
    if isinstance(exc, TypedNumberError):
        where = _where_written(ctx, exc.number)
        named = [*passages(quoted_from), where]  # numbers from several passages come one by one
        again = ", ".join(f"'{{{ref}}}'" for ref in named)
        fix = (f"it stands in {{{where}}}: if that is the one you mean, send this again with "
               f"quoted_from={f'[{again}]' if len(named) > 1 else again}" if where else
               f"{{{time}}} is a time of day: calculate with the times themselves, never with their digits. "
               "{p1.ends} - {p1.starts} is how long it takes, in minutes" if (time := _time_of(ctx, exc.number)) else
               "cite the held figure, or name the passage you read it in as quoted_from. If you estimated it, or "
               "converted it in your head, leave this calculation out: give the parts as the sources state them")
    return refused(f"{what}: {exc.message}. {fix}")
