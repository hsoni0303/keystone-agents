"""A spec as plain data: the document it would be in keystone.yaml, without what is at its default. From it come the
spec's content hash, its place in a database, and what changed between two versions."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from pydantic import BaseModel, SecretStr

from keystone.core.errors import ConfigError, Location, Problem
from keystone.core.features import Features
from keystone.core.plugins import ImplSpec
from keystone.core.settings import Given
from keystone.core.specparts import SpecPart
from keystone.core.specs import AgentSpec, MemberRef, parse_spec

Path = tuple[str | int, ...]
Foreign = Callable[[Path, Any], Any]
"""What stands for a value that is no plain data (a function, a class, a model object, a member given whole)."""

FROM = "$from"
"""`{$from: env:NAME}` stands for a value of the environment or a secret: it is never written down itself."""
BY_NAME = ("give it by name: a tool under `tools:`, a member as an agent of its own, a model under `models:`, a class "
           "or middleware by its import path")


class Change(BaseModel):
    """One field that two versions differ in."""

    field: str
    before: Any = None
    after: Any = None


def _is_set(model: BaseModel, name: str) -> bool:
    info = type(model).model_fields[name]
    return info.is_required() or bool(getattr(model, name) != info.get_default(call_default_factory=True))


def _plain(value: Any, foreign: Foreign, path: Path = (), *, whole: bool = False) -> Any:
    """`whole`: with every field, those at their default too."""
    if isinstance(value, SpecPart | Features | ImplSpec) and not (path and isinstance(value, AgentSpec)):
        told = {info.alias or name: _plain(getattr(value, name), foreign, (*path, name), whole=whole)
                for name, info in type(value).model_fields.items() if whole or _is_set(value, name)}
        return told["agent"] if isinstance(value, MemberRef) and len(told) == 1 else told
    if isinstance(value, SecretStr) and isinstance(value.get_secret_value(), Given):
        value = value.get_secret_value()
    if isinstance(value, Given):
        return {FROM: value.source}
    if isinstance(value, Mapping):
        return {str(k): _plain(v, foreign, (*path, str(k)), whole=whole) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_plain(v, foreign, (*path, i), whole=whole) for i, v in enumerate(value)]
    if value is None or isinstance(value, str | bool | int) or (isinstance(value, float) and math.isfinite(value)):
        return value
    return foreign(path, value)


def _by_name(_: Path, value: Any) -> str:
    name = getattr(value, "name", None) or getattr(value, "__qualname__", None) or type(value).__qualname__
    return f"<{type(value).__module__}.{name}>"


def _filled(value: Any, given: Callable[[str], Any]) -> Any:
    if isinstance(value, dict):
        return given(str(value[FROM])) if set(value) == {FROM} else {k: _filled(v, given) for k, v in value.items()}
    return [_filled(v, given) for v in value] if isinstance(value, list) else value


def read_doc(name: str, document: Mapping[str, Any], given: Callable[[str], Any]) -> AgentSpec:
    """The spec of a document that `spec_doc` made; `given` finds the values it doesn't hold. A ValueError says why
    there is none."""
    try:
        return parse_spec(name, _filled(document, given))
    except ConfigError as exc:
        raise ValueError(exc.message) from exc


def holds_given(value: Any) -> bool:
    """Whether a document names a value of the environment or a secret."""
    if isinstance(value, dict):
        return FROM in value or any(map(holds_given, value.values()))
    return isinstance(value, list) and any(map(holds_given, value))


def _by_content(path: Path, value: Any) -> str:
    """As far as a process elsewhere sees the same: a member by its hash, anything else by its name and what it says
    of itself."""
    if isinstance(value, AgentSpec):
        return spec_hash(value)
    return f"{_by_name(path, value)} {getattr(value, 'description', None) or getattr(value, '__doc__', None)}"


def _document(spec: AgentSpec, foreign: Foreign) -> dict[str, Any]:
    told: dict[str, Any] = _plain(spec, foreign)
    return {"kind": spec.kind, **{k: v for k, v in told.items() if k not in ("name", "kind")}}


def shown_doc(spec: AgentSpec) -> dict[str, Any]:
    """The spec as data to look at: Python objects by their name."""
    return _document(spec, _by_name)


def spec_doc(spec: AgentSpec) -> dict[str, Any]:
    """The spec as data that `read_doc` makes the same spec of. One that holds Python objects has none: refused,
    naming each."""
    problems: list[Problem] = []

    def refuse(path: Path, value: Any) -> None:
        where = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in path).lstrip(".")
        number, name = isinstance(value, float), _by_name(path, value)
        what = f"{value}, no finite number" if number else f"a Python object ({name}): a database can't keep it"
        problems.append(Problem(code="agents.not_data", message=f"{spec.name}: {where} is {what}",
                                location=Location(path=f"agents.{spec.name}.{where}"), fix=None if number else BY_NAME))

    document = _document(spec, refuse)
    if problems:
        raise ConfigError(f"agent '{spec.name}' can't be written down", problems=problems)
    return document


def spec_hash(spec: AgentSpec) -> str:
    """A content hash of a spec: equal specs hash equal; Python objects count by their name and description."""
    text = json.dumps([spec.name, _document(spec, _by_content)], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _differences(before: Any, after: Any, field: str) -> Iterator[Change]:
    if isinstance(before, dict) and isinstance(after, dict):
        for key in dict.fromkeys([*before, *after]):
            yield from _differences(before.get(key), after.get(key), f"{field}.{key}".lstrip("."))
    elif before != after:
        yield Change(field=field, before=before, after=after)


def changes(before: AgentSpec, after: AgentSpec) -> list[Change]:
    """The fields two versions of an agent differ in."""
    old, new = (_plain(spec, _by_name, whole=True) for spec in (before, after))
    return list(_differences(old, new, ""))
