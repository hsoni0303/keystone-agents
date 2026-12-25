"""Every setting there is, read from the models that validate them: `keystone settings` prints it, and the guide's
configuration reference is that output. A plug-in's own section is in it as soon as the plug-in is loaded."""

from __future__ import annotations

import json
import types
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, SecretStr
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from keystone.core.features import Features
from keystone.core.plugins import ImplSpec
from keystone.core.project import SECTIONS, ProjectConfig, section_type
from keystone.core.render import in_cell
from keystone.core.settings import RuntimeSettings
from keystone.core.specs import SPEC_TYPES, AgentSpec

PLAIN_TYPES = {str: "text", int: "whole number", float: "number", bool: "true · false", Path: "path",
               SecretStr: "secret text", Any: "any"}


@dataclass(frozen=True)
class Setting:
    path: str
    type: str
    default: str
    meaning: str


def settings_of(model: Any, path: str = "", *, skip: frozenset[str] = frozenset()) -> Iterator[Setting]:
    """Each setting under `model`, a settings model or a map of them; nested ones by their dotted path."""
    if not _is_model(model):
        named = _model_in(model)
        if named is not None:
            yield from settings_of(named, f"{path}.<name>" if path else "<name>")
        return
    for name, info in model.model_fields.items():
        if name in skip:
            continue
        key = info.alias or name
        where = f"{path}.{key}" if path else key
        yield Setting(where, _type(info.annotation), _default(info), info.description or "")
        nested = _model_in(info.annotation)
        if nested is not None and nested is not model:
            is_map, is_list = (_holds(info.annotation, kind) for kind in (dict, list))
            yield from settings_of(nested, where + (".<name>" if is_map else "[]" if is_list else ""))


def markdown(*only: str) -> str:
    """The reference as Markdown: every part of `keystone.yaml`, or the ones named."""
    parts = _parts()
    chosen = {k: v for k, v in parts.items() if not only or k in only}
    if unknown := sorted(set(only) - set(parts)):
        raise KeyError(", ".join(unknown))
    return "\n\n".join(_table(title, about, rows) for title, (about, rows) in chosen.items()) + "\n"


def _parts() -> dict[str, tuple[str, list[Setting]]]:
    shared = frozenset(AgentSpec.model_fields) - {"kind"}
    parts = {"project": ("The top level of the file.", list(settings_of(ProjectConfig, skip=frozenset({"features"})))),
             "features": ("Each is on unless you turn it off, for the app or for one agent.",
                          list(settings_of(Features))),
             "agents": ("What every agent has.", list(settings_of(AgentSpec, skip=frozenset({"name", "features"}))))}
    for kind, spec in SPEC_TYPES.items():
        parts[f"agents: {kind}"] = (f"What a `kind: {kind}` agent has besides.", list(settings_of(spec, skip=shared)))
    for name in SECTIONS:
        model = section_type(name)
        parts[name] = (_about(model), list(settings_of(model)))
    env = [Setting(f"KEYSTONE_{s.path.upper()}", s.type, s.default, s.meaning) for s in settings_of(RuntimeSettings)]
    parts["environment"] = ("Read from the environment or a `.env` file, not from `keystone.yaml`.", env)
    return parts


def _about(model: Any) -> str:
    named = model if _is_model(model) else _model_in(model)
    doc = " ".join((named.__doc__ or "").split()) if named is not None and "__doc__" in vars(named) else ""
    return f"By name. {doc}".strip() if not _is_model(model) else doc


def _table(title: str, about: str, rows: list[Setting]) -> str:
    lines = [f"## {title}", *([about] if about else []), "| Setting | Takes | Default | Meaning |\n|---|---|---|---|\n"
             + "\n".join(f"| `{r.path}` | {' | '.join(map(in_cell, (r.type, r.default, r.meaning)))} |" for r in rows)]
    return "\n\n".join(lines)


def _is_model(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, BaseModel) and annotation is not ImplSpec


def _model_in(annotation: Any) -> type[BaseModel] | None:
    """The settings model an annotation holds: itself, one of a union, or what a list or map contains."""
    if _is_model(annotation):
        found: type[BaseModel] = annotation
        return found
    return next((m for arg in get_args(annotation) if (m := _model_in(arg)) is not None), None)


def _holds(annotation: Any, kind: type) -> bool:
    return get_origin(annotation) is kind or any(_holds(a, kind) for a in get_args(annotation))


def _type(annotation: Any) -> str:
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        return _type(args[0])
    if origin is Literal:
        return " · ".join(f"`{a}`" for a in args)
    if origin in (Union, types.UnionType):
        return " · ".join(dict.fromkeys(_type(a) for a in args if a is not type(None)))
    if origin is list:
        return f"list of {_type(args[0])}"
    if origin in (dict, Mapping):
        return "settings by name" if _model_in(args[1]) else "map"
    if annotation is ImplSpec:
        return "`{impl: pkg.mod:obj}`"
    return "settings" if _is_model(annotation) else PLAIN_TYPES.get(annotation, "any")


def _default(info: FieldInfo) -> str:
    if info.is_required():
        return "required"
    value = info.get_default(call_default_factory=True) if info.default is PydanticUndefined else info.default
    if value is None or isinstance(value, BaseModel) or value in ({}, [], ""):
        return ""
    if isinstance(value, dict) and any(isinstance(v, BaseModel) for v in value.values()):
        return f"`{', '.join(value)}`"
    if isinstance(value, float) and not isinstance(value, bool):
        return f"`{value:.4g}`"
    return f"`{value if isinstance(value, str | Path) else json.dumps(value, default=str)}`"
