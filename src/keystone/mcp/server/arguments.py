"""A tool's arguments: the JSON schema it is listed with and the strict model a call is checked against, both made
from the operation's parameters. Unknown arguments are refused by name; an int is accepted as a string and a single
value as a list. Every tool also takes `limit` (rows to show) and `fields` (cut rows to these fields)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, create_model

from keystone.mcp.server.catalog import Operation, Param
from keystone.mcp.server.config import ServiceConfig

COMMON = ("limit", "fields")
"""What every tool takes, whatever its source has."""
PROBLEMS_TOLD = 8
SCALARS: dict[str, Any] = {"string": str, "integer": int, "number": float, "boolean": bool}


def _as_list(value: Any) -> Any:
    return value if isinstance(value, list | tuple) or value is None else [value]


def _py_type(schema: dict[str, Any], *, listed: bool = False) -> Any:
    if schema.get("enum"):
        base: Any = Literal[tuple(schema["enum"])]
    elif schema.get("type") == "array" or listed:
        item = schema.get("items", {}) if schema.get("type") == "array" else schema
        return Annotated[list[_py_type(item)], BeforeValidator(_as_list)]  # type: ignore[misc]
    else:
        base = SCALARS.get(str(schema.get("type")), Any)
    return base


def _json_type(schema: dict[str, Any], *, listed: bool, max_items: int | None) -> dict[str, Any]:
    keep = {k: v for k, v in schema.items() if k in ("type", "enum", "items", "format", "minimum", "maximum",
                                                       "default", "description")}
    if listed and schema.get("type") != "array":
        keep = {"type": "array", "items": keep, "description": schema.get("description", "")}
    if max_items and keep.get("type") == "array":
        keep["maxItems"] = max_items
    return keep


def offered(op: Operation, config: ServiceConfig, partition: str | None) -> list[Param]:
    """The parameters a caller may send: without the partition's own parameter, the ones it hides, or paging."""
    hidden = {config.paging.limit_param}
    if config.partition is not None:
        hidden.add(config.partition.param)
        hidden.update(config.partition.hides.get(partition or "", []))
    return [p for p in op.params if p.name not in hidden]


def input_schema(op: Operation, config: ServiceConfig, partition: str | None = None) -> dict[str, Any]:
    batch = op.facts.batch
    props: dict[str, Any] = {}
    for p in offered(op, config, partition):
        listed = batch is not None and batch.argument == p.name
        entry = _json_type(p.schema_, listed=listed, max_items=batch.max if listed and batch else None)
        if p.description and not entry.get("description"):
            entry["description"] = p.description
        props[p.name] = entry
    props["limit"] = {"type": "integer", "minimum": 1, "maximum": config.paging.max,
                      "description": f"rows to show in each list (default {config.paging.default})"}
    if op.starts_at(config) and config.paging.offset_param not in props:
        props[config.paging.offset_param] = {"type": "integer", "minimum": 0, "description": "rows to skip (default 0)"}
    props["fields"] = {"type": "array", "items": {"type": "string"},
                       "description": "cut each row to these fields (its key fields stay)"}
    required = [p.name for p in offered(op, config, partition) if p.required]
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def arguments_model(op: Operation, config: ServiceConfig) -> type[BaseModel]:
    """The strict model for every parameter the operation has (partition rules are checked before it)."""
    batch = op.facts.batch
    fields: dict[str, Any] = {}
    for p in op.params:
        if p.name == config.paging.limit_param:
            continue
        typ = _py_type(p.schema_, listed=batch is not None and batch.argument == p.name)
        fields[p.name] = (typ, ...) if p.required else (typ | None, None)
    fields["limit"] = (int, Field(default=config.paging.default, ge=1, le=config.paging.max))
    if op.starts_at(config) and config.paging.offset_param not in fields:
        fields[config.paging.offset_param] = (int, Field(default=0, ge=0))
    fields["fields"] = (Annotated[list[str], BeforeValidator(_as_list)] | None, None)
    made: type[BaseModel] = create_model(
        f"{op.name}_args", __config__=ConfigDict(extra="forbid", coerce_numbers_to_str=True), **fields)
    return made


def check(model: type[BaseModel], arguments: dict[str, Any]) -> dict[str, Any] | str:
    """The arguments as checked values, or what is wrong with them, phrased for the model."""
    try:
        return model.model_validate(arguments).model_dump(exclude_none=True)
    except ValidationError as exc:
        unknown = [str(e["loc"][0]) for e in exc.errors() if e["type"] == "extra_forbidden"]
        other = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors() if e["type"] != "extra_forbidden"]
        known = ", ".join(n for n in model.model_fields)
        parts = [f"unknown argument(s) {', '.join(unknown)} (this tool takes {known})"] if unknown else []
        return "Not valid: " + "; ".join(parts + other[:PROBLEMS_TOLD]) + "."
