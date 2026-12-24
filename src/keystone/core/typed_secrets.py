"""Secrets typed into a project's files, where `env:NAME` or `secret:name` belongs."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, get_args
from urllib.parse import urlsplit

from pydantic import BaseModel, SecretStr

from keystone.core.yamlio import PathKey

NAMES_ITS_PLACE = ("env:", "secret:", "service:env:", "service:secret:")
NO_SECRET = {"", "none"}
SENT_ALONG = {"headers", "env"}
CALLED_A_SECRET = re.compile(r"authorization|cookie|token|secret|password|api.?key|(^|[-_])key$", re.IGNORECASE)
"""Where the settings can't tell what is secret, its name does: in what is sent along, and in what a part of somebody's
own reads later."""


def typed_secrets(made: Any, written: Any, path: PathKey = ()) -> Iterator[PathKey]:
    """Where a secret stands in `written`, the settings as they are in the file. `made`: the same settings read, which
    know what is secret."""
    if isinstance(made, SecretStr):
        if _is_secret(written):
            yield path
    elif isinstance(made, BaseModel) and isinstance(written, Mapping):
        for name, info in type(made).model_fields.items():
            key = info.alias if info.alias and info.alias in written else name
            if key not in written:
                continue
            if key in SENT_ALONG or _holds_anything(info.annotation):
                yield from _called_secret(written[key], (*path, key))
            else:
                yield from typed_secrets(getattr(made, name), written[key], (*path, key))
    elif isinstance(made, Mapping) and isinstance(written, Mapping):
        for key in made.keys() & written.keys():
            yield from typed_secrets(made[key], written[key], (*path, key))
    elif isinstance(made, Sequence) and not isinstance(made, str) and isinstance(written, list):
        for i, (one, said) in enumerate(zip(made, written, strict=False)):
            yield from typed_secrets(one, said, (*path, i))


def _holds_anything(annotation: Any) -> bool:
    return annotation is Any or any(map(_holds_anything, get_args(annotation)))


def _called_secret(written: Any, path: PathKey) -> Iterator[PathKey]:
    if isinstance(written, Mapping):
        for name, value in written.items():
            if CALLED_A_SECRET.search(str(name)) and _is_secret(value):
                yield (*path, name)
            else:
                yield from _called_secret(value, (*path, name))
    elif isinstance(written, list):
        for i, value in enumerate(written):
            yield from _called_secret(value, (*path, i))


def _is_secret(value: Any) -> bool:
    if not isinstance(value, str) or value.strip().lower() in NO_SECRET or value.startswith(NAMES_ITS_PLACE):
        return False
    if "://" not in value:
        return True
    try:
        return bool(urlsplit(value).password)
    except ValueError:
        return True
