"""What an agent may hold when it is written over HTTP. A spec can name code to import, files to read, commands to run
and addresses to call: whoever could write any of these over HTTP could run what they like on the server. So a draft may
only name what the project already has (its tools, models, collections, members), and what is beyond that must stand in
the agent as the project has it: `middleware:` of an agent from keystone.yaml stays when its prompt is edited here."""

from __future__ import annotations

import json
from collections.abc import Iterator
from functools import partial
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from keystone.core.check import is_prompt_file
from keystone.core.errors import ConfigError, Location, Problem
from keystone.core.project import field_problems
from keystone.core.settings import given
from keystone.core.specdoc import holds_given, read_doc, spec_doc
from keystone.core.specparts import PLAIN, McpBinding
from keystone.core.specs import AgentSpec, parse_spec
from keystone.core.yamlio import LineMap

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST = 200_000
"""Characters of one agent: its instructions and settings."""
CODE = "it imports code"
READS = "it reads files of the server"
Found = Iterator[tuple[str, Any, str]]
"""What only the project's files may say: where it stands, what it says, and what it would do."""


def _named_models(spec: AgentSpec) -> Iterator[tuple[str, Any]]:
    yield "model", spec.model
    router = getattr(spec, "router", None)
    yield "router.model", router.model if router else None
    for i, sub in enumerate(spec.subagents):
        yield f"subagents[{i}].model", sub.model
    for part in ("answer", "report"):
        for by in ("rubric", "sources"):
            graded = getattr(getattr(spec, part, None), by, None)
            yield f"{part}.{by}.model", graded.model if graded else None
    summary = (spec.context or {}).get("summary")
    yield "context.summary.model", summary.get("model") if isinstance(summary, dict) else None


def _beyond(document: dict[str, Any], spec: AgentSpec, keystone: Keystone) -> Found:
    """Everything in the draft that would reach outside what the project has made for its agents."""
    yield from _code(document)
    yield from _files(document, spec, keystone)
    if holds_given(document.get("context")):
        yield "context", document["context"], "it names a value of the server's environment"
    models = keystone.models.names()
    for where, model in _named_models(spec):
        if model is not None and model not in models:
            yield where, model, f"the project's models are {', '.join(models) or 'not listed by name'}"
    given = {part for s in keystone.registry.files.values() for part in s.computer}
    if not given.issuperset(spec.computer):
        yield "computer", document["computer"], "no agent of the project's files has these parts of a computer"
    if spec.mcp is not None and not _bound(spec.mcp, keystone):
        yield "mcp", document["mcp"], "no agent of the project's files reads this server with these scopes"


def _code(document: dict[str, Any]) -> Found:
    for name, why in (("graph", CODE), ("a2a", "it sends questions to an address")):
        if name in document:
            yield name, document[name], why
    for i, ref in enumerate(document.get("middleware", [])):
        yield f"middleware[{i}]", ref, CODE
    for i, ref in enumerate(document.get("tools", [])):
        if not isinstance(ref, str):
            yield f"tools[{i}]", ref, "a tool's settings can name code, files and addresses"
    for part in ("answer", "report"):
        said = document.get(part, {})
        schema = said.get("schema")
        if schema not in (None, PLAIN, "keystone.Answer", "keystone.Report"):
            yield f"{part}.schema", schema, CODE
        for i, criterion in enumerate((said.get("rubric") or {}).get("criteria", [])):
            if not isinstance(criterion, str):
                yield f"{part}.rubric.criteria[{i}]", criterion, CODE
            elif is_prompt_file(criterion):
                yield f"{part}.rubric.criteria[{i}]", criterion, READS


def _files(document: dict[str, Any], spec: AgentSpec, keystone: Keystone) -> Found:
    for name in ("prompt", "base_prompt"):
        if is_prompt_file(getattr(spec, name)):
            yield name, document[name], READS
    packed = {p.name for p in keystone.pack.skills} if keystone.pack is not None else set()
    for i, ref in enumerate(document.get("skills", [])):
        if ref not in packed:
            yield f"skills[{i}]", ref, READS
    if spec.filesystem is not None and spec.filesystem.backend not in ("state", "store"):
        yield "filesystem", document["filesystem"], "it opens files of the server, or runs commands"


def _bound(asked: McpBinding, keystone: Keystone) -> bool:
    """Whether the files' own agents already read as much of the server as this asks."""
    known = [set(s.mcp.scopes) for s in keystone.registry.files.values() if s.mcp and s.mcp.server == asked.server]
    scopes = set(asked.scopes)
    return scopes in known or bool(scopes and scopes <= set().union(*known))


def _standing(keystone: Keystone, name: str) -> list[dict[str, Any]]:
    """The agent as the project has it: in its files, and as it is used now."""
    return [spec_doc(agents[name]) for agents in (keystone.registry.files, keystone.agents) if name in agents]


def _parts(document: dict[str, Any], where: str) -> list[Any]:
    """What a document says at a place; for an entry of a list, every entry of it: they may be put in another order."""
    field, *inner = where.partition("[")[0].split(".")
    value = document.get(field)
    for key in inner:
        value = value.get(key) if isinstance(value, dict) else None
    return value if "[" in where and isinstance(value, list) else [value]


def read_draft(keystone: Keystone, name: str, document: dict[str, Any]) -> tuple[AgentSpec | None, list[Problem]]:
    """The agent a person wrote, or every reason why it can't be taken. Nothing it names is touched."""
    def problem(code: str, message: str, where: str = "", fix: str | None = None) -> Problem:
        return Problem(code=code, message=f"{name}: {message}", fix=fix,
                       location=Location(path=f"agents.{name}{'.' if where else ''}{where}"))

    if len(json.dumps(document)) > LONGEST:
        return None, [problem("agents.too_long", f"an agent may have {LONGEST:,} characters")]
    if document.get("name", name) != name:
        return None, [problem("agents.renamed", "an agent keeps its name", "name", "save it as a new agent")]
    try:
        spec = parse_spec(name, document)
        written = spec_doc(spec)
        standing = _standing(keystone, name)
    except ValidationError as exc:
        return None, field_problems(exc, LineMap(), ("agents", name))
    except ConfigError as exc:  # it holds Python objects, so it can only be changed where they are
        return None, exc.problems
    except ValueError as exc:
        return None, [problem("config.invalid", str(exc), "kind")]
    found = [problem("agents.only_in_files", f"{where} can't be set here: {why}", where,
                     "set it in the project's files, or leave it as it is there")
             for where, value, why in _beyond(written, spec, keystone)
             if not any(value in _parts(before, where) for before in standing)]
    if found:
        return None, found
    try:
        return read_doc(name, written, partial(given, root=keystone.builder.root)), []
    except ValueError as exc:
        return None, [problem("config.invalid", str(exc))]
