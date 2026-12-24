"""Secrets taken out of what is written down: those this app was given, wherever they stand, and anything that has the
shape of one."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from pydantic import BaseModel, SecretStr

from keystone.core.settings import Given
from keystone.observability.work import HERE

MASK = "[secret]"
SHORTEST = 8
"""Shorter values are not looked for: they would turn up in ordinary words."""
NAMED_SO = r"[\w-]*(?:api[_-]?key|secret|token|password|passwd|credential|private[_-]?key)"
_NAMED = re.compile(NAMED_SO + "s?", re.IGNORECASE)
SHAPES = re.compile("|".join((
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    r"(?<=\bBearer )[\w.~+/-]{8,}=*", r"(?<=\bBasic )[A-Za-z0-9+/]{12,}=*",
    r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*",
    r"\b(?:sk|pk|rk)-[\w-]{16,}", r"\bgh[pousr]_\w{20,}", r"\bgithub_pat_\w{20,}", r"\bAKIA[0-9A-Z]{16}\b",
    r"\bxox[abprs]-[\w-]{10,}", r"\bAIza[\w-]{30,}",
    r"(?<=://)[^\s/:@]*:[^\s/@]+(?=@)",
    rf"(?i:(?<![\w-]){NAMED_SO}(?:\s*=\s*[\"']?|[\"']\s*:\s*[\"']|\s*:\s*(?=\S*\d)))"
    r"(?P<value>[^\s\"'&,;}]{6,})")), re.DOTALL)


def secrets_in(value: Any) -> Iterator[str]:
    """The secrets among settings: what is marked as one, and what came from a secrets file or a variable named so."""
    if isinstance(value, SecretStr):
        yield value.get_secret_value()
    elif isinstance(value, Given):
        if value.source.startswith("secret:") or _NAMED.search(value.source):
            yield str(value)
    elif isinstance(value, BaseModel):
        for name in (*type(value).model_fields, *(value.model_extra or {})):
            yield from secrets_in(getattr(value, name))
    elif isinstance(value, Mapping):
        for one in value.values():
            yield from secrets_in(one)
    elif isinstance(value, list | tuple | set | frozenset):
        for one in value:
            yield from secrets_in(one)


def secrets_of_the_process() -> Iterator[str]:
    """The values of environment variables that are named like a secret."""
    return (value for name, value in os.environ.items() if _NAMED.fullmatch(name))


class Masks:
    """Takes secrets out of texts."""

    def __init__(self, known: Iterable[str] = ()) -> None:
        self._known: re.Pattern[str] | None = None
        self.knows(known)

    def knows(self, secrets: Iterable[str]) -> None:
        """Look for these from now on, in place of the ones before."""
        long = sorted({s for s in secrets if len(s) >= SHORTEST}, key=len, reverse=True)
        self._known = re.compile("|".join(map(re.escape, long))) if long else None

    def text(self, text: str) -> str:
        """The text without them, nor the token of the person whose run this is."""
        if token := _token_here():
            text = text.replace(token, MASK)
        if self._known is not None:
            text = self._known.sub(MASK, text)
        return SHAPES.sub(_masked, text)

    def all_of(self, value: Any) -> Any:
        """The same for every text in a value made of dicts and lists. What stands under a secret's name goes whole."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {key: MASK if isinstance(key, str) and isinstance(one, str) and one and _NAMED.fullmatch(key)
                    else self.all_of(one) for key, one in value.items()}
        if isinstance(value, list | tuple):
            return [self.all_of(one) for one in value]
        return value


def _token_here() -> str | None:
    here = HERE.get()
    token = here.ctx.principal.token if here is not None and here.ctx is not None else None
    return token.get_secret_value() if token is not None else None


def _masked(found: re.Match[str]) -> str:
    named = found.group("value")
    return found.group()[:-len(named)] + MASK if named else MASK
