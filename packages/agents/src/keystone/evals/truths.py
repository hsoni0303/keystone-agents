"""What is true when a case runs, asked for then and never written into the case: data moves, and a figure copied from
an old run would call a right answer wrong."""

from __future__ import annotations

import re
from typing import Any, TypeVar

from pydantic import BaseModel

from keystone.core.errors import ConfigError, described
from keystone.core.plugins import called, import_object
from keystone.core.references import tokens, with_strings
from keystone.evals.cases import TruthCall

M = TypeVar("M", bound=BaseModel)
_TRUTH = re.compile(r"\$truth((?:\.\w+|\[\d+\])*)")


class TruthError(ConfigError):
    """What is true could not be found out, or doesn't have what the case asks of it."""

    code = "evals.truth"


async def truth_of(call: TruthCall | None) -> Any:
    if call is None:
        return None
    ask = import_object(call.python) if isinstance(call.python, str) else call.python
    if not callable(ask):
        raise TruthError(f"{call.python} can't be called", fix="name a function that returns what is true")
    try:
        return await called(ask, **call.args)
    except Exception as exc:
        raise TruthError(f"what is true could not be read: {described(exc)}") from exc


def part(truth: Any, path: str) -> Any:
    """`.rows[0].title` of a truth; a name on a list is that column of its rows."""
    node = truth
    for key in tokens(path):
        try:
            if isinstance(key, str) and isinstance(node, list | tuple):
                node = [row[key] for row in node]
            elif isinstance(key, str) and not isinstance(node, dict):
                node = getattr(node, key)
            else:
                node = node[key]
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise TruthError(f"the truth has no {path.lstrip('.')}") from exc
    return node


def _filled(text: str, truth: Any) -> Any:
    if (whole := _TRUTH.fullmatch(text)) is not None:
        return part(truth, whole[1])
    return _TRUTH.sub(lambda m: str(part(truth, m[1])), text)


def with_truth(expected: M, truth: Any) -> M:
    """What is expected, with `$truth` filled in."""
    if truth is None and "$truth" not in expected.model_dump_json(by_alias=True, fallback=repr):
        return expected
    written = expected.model_dump(by_alias=True, exclude_defaults=True)
    return type(expected).model_validate(with_strings(written, lambda text: _filled(text, truth)))
