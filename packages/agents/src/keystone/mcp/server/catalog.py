"""The catalogue: one tool per OpenAPI operation that is safe to call, named from its path, with the facts from
`tools.yaml`. Every problem in the contract or the config is found at load time and reported at once."""

from __future__ import annotations

import json
import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from keystone.core.errors import ConfigError, Problem
from keystone.mcp.facts import Paging, ToolFacts
from keystone.mcp.server.config import CALLABLE, Level, ServiceConfig, ToolRule

CONTRACT_S = 30.0
"""How long a server may take to hand over its contract."""
REFERENCES = 20
"""Followed from one to the next in a contract: more is a circle."""
METHODS = ("get", "post", "put", "patch", "delete")
SEVERITY: tuple[Level, ...] = ("destructive", "write", "request", "download", "simulation", "read")
"""When an operation matches several risk patterns, the first level here wins: the most careful one."""


class Param(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    where: Literal["query", "path", "body"]
    schema_: dict[str, Any] = Field(default_factory=dict, alias="schema")
    required: bool = False
    description: str = ""


class Operation(BaseModel):
    key: str
    method: str
    path: str
    name: str
    description: str = ""
    level: Level | Literal["unavailable"] = "read"
    reason: str | None = None
    params: list[Param] = Field(default_factory=list)
    facts: ToolFacts = Field(default_factory=ToolFacts)
    paged: bool = False

    def starts_at(self, config: ServiceConfig) -> str | None:
        """The argument a caller gives a page's first row in: the source's own, or ours where the source sends all."""
        if self.paged and self.param(config.paging.offset_param) is None:
            return None
        return config.paging.offset_param

    @property
    def callable(self) -> bool:
        return self.level in CALLABLE

    def param(self, name: str) -> Param | None:
        return next((p for p in self.params if p.name == name), None)


class Catalog(BaseModel):
    service: str
    operations: list[Operation]

    def tools(self) -> list[Operation]:
        return [op for op in self.operations if op.callable]

    def tool(self, name: str) -> Operation | None:
        return next((op for op in self.tools() if op.name == name), None)

    def unavailable(self) -> dict[str, str]:
        return {op.key: op.reason or "" for op in self.operations if op.level == "unavailable"}


def load_openapi(source: str | Path) -> dict[str, Any]:
    """An OpenAPI document from a URL or a JSON/YAML file."""
    if isinstance(source, str):
        text = httpx.get(source, timeout=CONTRACT_S).raise_for_status().text
    else:
        if not source.exists():
            raise ConfigError(f"no OpenAPI document at {source}", fix="set `openapi:` in tools.yaml to a file or URL")
        text = source.read_text(encoding="utf-8")
    data = json.loads(text) if text.lstrip().startswith("{") else yaml.safe_load(text)
    if not isinstance(data, dict) or "paths" not in data:
        raise ConfigError(f"{source} is not an OpenAPI document (no `paths`)")
    return data


def name_from_path(path: str) -> str:
    """`/orders/by-customer` -> `orders_by_customer`; path parameters are dropped."""
    parts = [p for p in path.strip("/").split("/") if p and not p.startswith("{")]
    return re.sub(r"[^a-z0-9]+", "_", "_".join(parts).lower()).strip("_")


def matches(pattern: str, method: str, path: str) -> bool:
    """`GET /orders/*`, `* /admin/*`, `DELETE *`."""
    want_method, _, want_path = pattern.strip().partition(" ")
    if not want_path:
        want_method, want_path = "*", want_method
    return fnmatchcase(method.upper(), want_method.upper()) and fnmatchcase(path, want_path.strip())


def build_catalog(config: ServiceConfig, spec: dict[str, Any]) -> Catalog:
    problems: list[Problem] = []
    ops = [_operation(config, path, method, body)
           for path, item in (spec.get("paths") or {}).items()
           for method, body in item.items() if method in METHODS and isinstance(body, dict)]
    for op in ops:
        op.params = _params(spec, (spec["paths"][op.path].get("parameters") or []), _raw(spec, op), problems, op.key)
        op.paged = op.param(config.paging.limit_param) is not None
    _check_names(ops, problems)
    _apply_rules(config, [op for op in ops if op.callable], problems)
    _check_stale(config, ops, problems)
    if problems:
        raise ConfigError(f"{config.service}: {len(problems)} problem(s) in the catalogue", problems=problems)
    return Catalog(service=config.service, operations=ops)


def _raw(spec: dict[str, Any], op: Operation) -> dict[str, Any]:
    found: dict[str, Any] = spec["paths"][op.path][op.method.lower()]
    return found


def _operation(config: ServiceConfig, path: str, method: str, body: dict[str, Any]) -> Operation:
    key = f"{method.upper()} {path}"
    level = _level(config, method, path)
    reason = next((why for pattern, why in config.unavailable.items() if matches(pattern, method, path)), None)
    description = (body.get("summary") or body.get("description") or "").strip()
    return Operation(key=key, method=method.upper(), path=path, name=config.names.get(key) or name_from_path(path),
                     description=description, level="unavailable" if reason else level, reason=reason)


def _level(config: ServiceConfig, method: str, path: str) -> Level:
    for level in SEVERITY:
        if any(matches(p, method, path) for p in config.risk.get(level, [])):
            return level
    return "read" if method.upper() == "GET" else "write"


def _resolve(spec: dict[str, Any], node: Any) -> Any:
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < REFERENCES:
        target: Any = spec
        for part in str(node["$ref"]).removeprefix("#/").split("/"):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        node, seen = target, seen + 1
    return node


def _whole(spec: dict[str, Any], node: Any, within: tuple[str, ...] = ()) -> Any:
    """A schema with what it refers to written out: a tool is listed by itself, without the contract. What contains
    itself is left open there."""
    if isinstance(node, list):
        return [_whole(spec, n, within) for n in node]
    if not isinstance(node, dict):
        return node
    if isinstance(ref := node.get("$ref"), str):
        beside = {k: v for k, v in node.items() if k != "$ref"}
        found = {} if ref in within else _whole(spec, _resolve(spec, {"$ref": ref}), (*within, ref))
        return {**found, **_whole(spec, beside, within)}
    return _plain({k: _whole(spec, v, within) for k, v in node.items()})


def _plain(schema: dict[str, Any]) -> dict[str, Any]:
    """One that may also be null is what it is otherwise: here an argument is optional by being left out."""
    for key in ("anyOf", "oneOf", "allOf"):
        choices = schema.get(key)
        kinds = [k for k in choices if k != {"type": "null"}] if isinstance(choices, list) else []
        if len(kinds) == 1 and isinstance(kinds[0], dict):
            schema = {**kinds[0], **{k: v for k, v in schema.items() if k != key}}
    named = schema.get("type")
    if isinstance(named, list) and len(some := [k for k in named if k != "null"]) == 1:
        schema = {**schema, "type": some[0]}
    return {k: v for k, v in schema.items() if not (k == "default" and v is None)}


def _params(spec: dict[str, Any], shared: list[Any], raw: dict[str, Any], problems: list[Problem],
            key: str) -> list[Param]:
    found: dict[str, Param] = {}
    for item in [*shared, *(raw.get("parameters") or [])]:
        p = _resolve(spec, item)
        where = p.get("in")
        if where not in ("query", "path"):
            continue
        found[p["name"]] = Param(name=p["name"], where=where, schema=_whole(spec, p.get("schema") or {}),
                                 required=bool(p.get("required") or where == "path"),
                                 description=p.get("description", ""))
    body = _resolve(spec, ((raw.get("requestBody") or {}).get("content") or {}).get("application/json", {}))
    schema = _resolve(spec, body.get("schema") or {}) if isinstance(body, dict) else {}
    if schema and schema.get("type", "object") != "object":
        problems.append(Problem(code="mcp.body", message=f"{key}: a JSON body must be an object to become arguments"))
    required = set(schema.get("required") or [])
    for name, raw_prop in (schema.get("properties") or {}).items():
        if name in found:
            problems.append(Problem(code="mcp.param_clash", message=f"{key}: '{name}' is both a parameter and a "
                                    "body field", fix="rename one in the API"))
            continue
        prop = _whole(spec, raw_prop)
        found[name] = Param(name=name, where="body", schema=prop, required=name in required,
                            description=prop.get("description", ""))
    return list(found.values())


def _check_names(ops: list[Operation], problems: list[Problem]) -> None:
    seen: dict[str, str] = {}
    for op in (o for o in ops if o.callable):
        if not op.name:
            problems.append(Problem(code="mcp.name", message=f"{op.key} gives no tool name",
                                    fix=f"name it under `names:`, e.g. '{op.key}': my_tool"))
        elif op.name in seen:
            problems.append(Problem(code="mcp.name_clash", message=f"{op.key} and {seen[op.name]} both make tool "
                                    f"'{op.name}'", fix=f"name one under `names:`, e.g. '{op.key}': other_name"))
        else:
            seen[op.name] = op.key


def _apply_rules(config: ServiceConfig, tools: list[Operation], problems: list[Problem]) -> None:
    by_name = {op.name: op for op in tools}
    for name, rule in config.tools.items():
        if name not in by_name:
            problems.append(Problem(code="mcp.unknown_tool", message=f"tools.{name}: no such tool in the catalogue",
                                    fix=f"use one of: {', '.join(sorted(by_name))}"))
        elif rule.batch and by_name[name].param(rule.batch.argument) is None:
            problems.append(Problem(code="mcp.unknown_param", message=f"tools.{name}.batch: '{name}' has no "
                                    f"argument '{rule.batch.argument}'"))
    for op in tools:
        found = config.tools.get(op.name) or ToolRule()
        scope = next((s for s, pats in config.scopes.items() if any(fnmatchcase(op.name, p) for p in pats)), None)
        roles = {p.name: config.param_roles[p.name] for p in op.params if p.name in config.param_roles}
        op.facts = ToolFacts(scope=scope, risk="read" if op.level == "read" else "simulation",
                             kind=found.kind or "view", batch=found.batch,
                             paging=Paging(offset=op.starts_at(config), max=config.paging.max), roles=roles,
                             whole=found.whole, as_of=found.as_of, origin=found.origin, outside=found.outside,
                             units=found.units, meanings=found.meanings)
        op.description = found.description or op.description


def _check_stale(config: ServiceConfig, ops: list[Operation], problems: list[Problem]) -> None:
    tools = [op for op in ops if op.callable]
    for scope, patterns in config.scopes.items():
        for p in patterns:
            if not any(fnmatchcase(op.name, p) for op in tools):
                problems.append(Problem(code="mcp.stale", message=f"scopes.{scope}: '{p}' matches no tool"))
    for level, patterns in config.risk.items():
        for p in patterns:
            if not any(matches(p, op.method, op.path) for op in ops):
                problems.append(Problem(code="mcp.stale", message=f"risk.{level}: '{p}' matches no operation"))
    for p in config.unavailable:
        if not any(matches(p, op.method, op.path) for op in ops):
            problems.append(Problem(code="mcp.stale", message=f"unavailable: '{p}' matches no operation"))
    _check_named(config, ops, problems)


def _check_named(config: ServiceConfig, ops: list[Operation], problems: list[Problem]) -> None:
    for key in config.names:
        if key not in {op.key for op in ops}:
            problems.append(Problem(code="mcp.stale", message=f"names: no operation '{key}'"))
    known = {p.name for op in ops for p in op.params}
    for name in [*config.param_roles, *([config.partition.param] if config.partition else [])]:
        if name not in known:
            problems.append(Problem(code="mcp.unknown_param", message=f"'{name}' is not a parameter of any operation"))
