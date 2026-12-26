"""What keystone knows about a tool (`ToolMeta`, kept in the tool's metadata), and tools whose arguments are a pydantic
model's fields with the tool runtime injected (the runtime is never shown to the model). Every area that makes tools
(tools, mcp, sandbox, artifacts) uses these."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Any, Literal, TypeVar

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, InjectedToolArg, StructuredTool
from pydantic import BaseModel, Field, ValidationError, create_model

from keystone.core.errors import ConfigError
from keystone.core.run import current
from keystone.core.strict import Strict

M = TypeVar("M", bound=BaseModel)

Runtime = ToolRuntime[Any, Any]
"""Annotate a tool's `runtime` parameter with this: a bare `ToolRuntime` expects no context and warns about ours."""


def messages_of(runtime: Any) -> list[Any]:
    """The messages the calling agent sees."""
    return list((getattr(runtime, "state", None) or {}).get("messages", []))


def with_runtime(schema: type[BaseModel]) -> type[BaseModel]:
    """`schema` plus a hidden `runtime` field, so a tool built on it gets the tool runtime injected."""
    made: type[BaseModel] = create_model(
        schema.__name__, __base__=schema, __doc__=schema.__doc__,
        runtime=(Annotated[Any, InjectedToolArg], Field(default=None, exclude=True)))
    return made


def schema_tool(name: str, description: str, schema: type[BaseModel],
                coroutine: Callable[..., Awaitable[Any]]) -> StructuredTool:
    """A tool taking `schema`'s fields as its arguments. `coroutine(runtime, **fields)` is called with the runtime."""
    return StructuredTool.from_function(coroutine=coroutine, name=name, description=description,
                                        args_schema=with_runtime(schema))


def own_tool(coroutine: Callable[..., Awaitable[Any]], *, schema: type[BaseModel] | None = None,
             description: str | None = None, holds: bool = False, **facts: Any) -> BaseTool:
    """One of keystone's own tools, called as its function is. `holds`: what it returns is held, so it answers with
    (what the model sees, the ids of the results), as `keystone.core.holding` makes them."""
    made = StructuredTool.from_function(coroutine=coroutine, name=coroutine.__name__, description=description,
                                        args_schema=with_runtime(schema) if schema else None,
                                        response_format="content_and_artifact" if holds else "content")
    return with_meta(made, kind="keystone", holds=holds, **facts)


def field_problems(exc: ValidationError) -> list[tuple[str, str]]:
    """What is wrong with some fields, each with its place (`steps[1].member`; empty for the whole)."""
    said = {"extra_forbidden": "there is no such field here"}
    return [("".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in e["loc"]).removeprefix("."),
             said.get(e["type"], e["msg"].removeprefix("Value error, "))) for e in exc.errors()[:10]]


def problems_said(exc: ValidationError, whole: str) -> str:
    """The same in a line. `whole`: what to call the whole."""
    return "; ".join(f"{place or whole}: {why}" for place, why in field_problems(exc))


def parse_fields(schema: type[M], fields: dict[str, Any]) -> M | str:
    """`fields` as `schema`, or the validation problems phrased for the model."""
    try:
        return schema.model_validate({k: v for k, v in fields.items() if k in schema.model_fields})
    except ValidationError as exc:
        return f"Not valid: {problems_said(exc, '(whole)')}. Send it again with those fields fixed."


Kind = Literal["view", "rows", "master", "action", "keystone"]
Risk = Literal["read", "simulation", "download", "write", "destructive"]
META_KEY = "keystone"


class ToolMeta(Strict):

    kind: Kind = "view"
    scope: str | None = None
    risk: Risk = "read"
    approval: Literal["none", "required"] = "none"
    returns: Literal["data", "report"] = Field(default="data", description=(
        "`report`: what another agent wrote, whose typed figures are no source to quote"))
    whole: bool = False
    holds: bool = False
    outside: bool = Field(default=False, description="returns what people outside wrote (mail, issues, files): shown "
                                                     "fenced, and named when an action waits for approval")
    needs_person: bool = Field(default=False, description="only for a run whose person is there")
    lasting: bool = Field(default=False, description="needs no approval, but what it does stays after the run (a note, "
                                                     "a click on a page): a try run only writes it down")
    slow: bool = Field(default=False, description="takes long: the agent goes on meanwhile")
    repeatable: bool = Field(default=False, description="a write that happens once however often it is made with the "
                                                        "same `call_key`: one that a crash cut short is made again")
    polled: bool = Field(default=False, description="asked again and again until its answer changes, such as the state "
                                                    "of a job: the same call with the same answer is no mistake")
    check: Callable[..., Awaitable[bool | None]] | None = Field(default=None, description=(
        "`async (args, said) -> bool | None` of a tool that acts: reads back whether it worked; None: it can't tell"))
    long: bool | dict[str, list[Any]] = Field(default=False, description=(
        "takes minutes by its nature; `{kind: [slides]}`: with one of these values of an argument. The person's "
        "assistant doesn't use it in its own chat where `channels.long_work` is `send_on`"))
    does: str | None = Field(default=None, description=(
        "what is done once it worked: `starts`, `arranges`, `remembers`, `changes`, or a word of your own that the "
        "pack's words.yaml has the sentences for. An answer that says so without it goes back (the check `done`)"))
    checks_arguments: bool = Field(default=False, description="says itself what is wrong with its arguments")
    as_of: str | None = Field(default=None, description=(
        "the field with the time the figures are from, such as `period.end` or `rows.day` (default: when it was read)"))
    origin: str | None = Field(default=None, description="who publishes what it returns, as a reader knows them")
    units: dict[str, str] = Field(default_factory=dict)
    meanings: dict[str, str] = Field(default_factory=dict)


def takes_long(tool: BaseTool, args: Mapping[str, Any]) -> bool:
    long = meta_of(tool).long
    return any(args.get(name) in values for name, values in long.items()) if isinstance(long, dict) else long


def meta_of(tool: BaseTool) -> ToolMeta:
    found = (tool.metadata or {}).get(META_KEY)
    if isinstance(found, ToolMeta):
        return found
    return ToolMeta.model_validate(found) if isinstance(found, dict) else ToolMeta()


def parameters_of(tool: BaseTool) -> dict[str, Any]:
    """The JSON schema of the arguments a model is shown for a tool."""
    shown = tool.tool_call_schema
    if isinstance(shown, dict):
        return shown
    return shown.model_json_schema() if issubclass(shown, BaseModel) else shown.schema()


def definitions(parameters: dict[str, Any]) -> dict[str, Any]:
    """What the parts of a tool's JSON schema may refer to by name."""
    return parameters.get("$defs") or parameters.get("definitions") or {}


def choices(schema: dict[str, Any], defs: dict[str, Any]) -> list[dict[str, Any]]:
    """The JSON schemas a value may follow, each with what it refers to in place."""
    if "$ref" in schema:
        return choices(defs.get(schema["$ref"].rsplit("/", 1)[-1]) or {"type": "object"}, defs)
    offered = schema.get("anyOf") or schema.get("oneOf") or schema.get("allOf")
    return [one for choice in offered for one in choices(choice, defs)] if offered else [schema]


def call_key(runtime: Any) -> str:
    """Names this very call of a tool, also when it is made again after a crash. Hand it to a service that knows such
    keys (`Idempotency-Key`), or look for it before you write, and mark the tool `repeatable`."""
    return current(runtime).key_of(runtime.tool_call_id)


def writes(tool: BaseTool) -> bool:
    """Whether a tool changes something outside the run."""
    meta = meta_of(tool)
    return meta.risk == "write" or meta.kind == "action" or meta.approval == "required"


def with_meta(tool: BaseTool, meta: ToolMeta | dict[str, Any] | None = None, **fields: Any) -> BaseTool:
    """`tool` with keystone metadata attached (merged over what it already has). A tool that writes always needs
    approval."""
    current = meta_of(tool).model_dump(exclude_unset=True)
    given = meta.model_dump(exclude_unset=True) if isinstance(meta, ToolMeta) else dict(meta or {})
    merged = ToolMeta.model_validate({**current, **given, **fields})
    if merged.risk == "destructive":
        raise ConfigError(f"tool '{tool.name}' is destructive; destructive operations never become tools",
                          fix="offer a draft_request for it instead, approved outside the run")
    if (merged.risk == "write" or merged.kind == "action") and merged.approval != "required":
        merged = merged.model_copy(update={"approval": "required"})
    tool.metadata = {**(tool.metadata or {}), META_KEY: merged}
    return tool
