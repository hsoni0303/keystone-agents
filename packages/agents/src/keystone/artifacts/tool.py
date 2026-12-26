"""`make_artifact`: the tool agents make files with, and the list of what was made in the chat."""

from __future__ import annotations

import json
from typing import Any, Literal

from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from pydantic import Field, create_model

from keystone.artifacts.kinds import ArtifactError
from keystone.artifacts.maker import Artifacts, Order, as_held
from keystone.core.errors import KeystoneError
from keystone.core.holding import refused, view_of
from keystone.core.references import find_result, resolve, unresolved_reason
from keystone.core.results import Result
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, messages_of, own_tool

NAME = "make_artifact"
ARTIFACT_TOOLS = frozenset({NAME})
"""Tools the `artifacts` feature switch takes away."""
LONGEST_TEXT, LONGEST_LIST, LONGEST_CONTENTS = 240, 12, 6_000
"""What the one who asked is shown of a file's contents: characters of a text, entries of a list, characters in all."""


def made_files(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the person's question when files were made in the chat (a context provider)."""
    held = ctx.results.all("artifact")
    if not held:
        return None
    return "Files made in this chat (make_artifact with `revises` changes one):\n" + "\n".join(
        f"- {r.id}: {r.value['kind']} '{r.value['title']}'" for r in held)


def _sources(ctx: RunContext, sources: list[str]) -> list[str]:
    refs = [s.strip().strip("{}") for s in sources if s.strip()]
    for ref in refs:
        if resolve(ref, ctx.results) is None:
            raise ArtifactError(unresolved_reason(ref, ctx.results))
    return refs


def _held(ctx: RunContext) -> str:
    held = [r for r in ctx.results.all() if r.kind != "artifact"]
    return ", ".join(f"{r.id} ({r.source or r.kind})" for r in held[-30:])


def _earlier(ctx: RunContext, ref: str) -> Result:
    found = find_result(ref, ctx.results)
    if found is None or found[0].kind != "artifact":
        raise ArtifactError(f"'{ref}' is no artifact of this chat", fix="name one as art1")
    return found[0]


def _beside(runtime: Any) -> list[str]:
    """What the same message asks to have made besides this one."""
    last = next((m for m in reversed(messages_of(runtime)) if isinstance(m, AIMessage)), None)
    calls = [c for c in (last.tool_calls if last else []) if c["name"] == NAME and c["id"] != runtime.tool_call_id]
    return [f"{c['args'].get('kind')}: {str(c['args'].get('brief'))[:300]}" for c in calls]


def _contents(spec: dict[str, Any]) -> str:
    """What is in a file, for the one who asked: they see no more of it than its measures otherwise, and would guess."""
    def short(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: made for k, v in value.items() if k != "claims" and (made := short(v)) not in (None, "", [], {})}
        if isinstance(value, list):
            more = [f"… and {len(value) - LONGEST_LIST} more"] if len(value) > LONGEST_LIST else []
            return [short(v) for v in value[:LONGEST_LIST]] + more
        if isinstance(value, str) and len(value) > LONGEST_TEXT:
            return value[:LONGEST_TEXT].rstrip() + " …"
        return value

    text = json.dumps(short(spec), ensure_ascii=False) if spec else ""
    return text if len(text) <= LONGEST_CONTENTS else text[:LONGEST_CONTENTS] + " …"


def make_artifact_tool(artifacts: Artifacts) -> BaseTool:
    """The tool for these kinds. Several calls in one message run at the same time."""
    names = tuple(artifacts.kinds)
    kind_type: Any = Literal[names]
    args = create_model(
        "MakeArtifact",
        kind=(kind_type, Field(description="which kind of file")),
        brief=(str, Field(description="what it is for, who reads it, and what it must show, in full: whoever writes "
                                      "it sees this and the sources, not the chat")),
        sources=(list[str], Field(default_factory=list, description=(
            "the held results it is made from, by reference: every list and figure it needs, e.g. ['q1.rows', "
            "'c1.value']"))),
        title=(str | None, Field(default=None, description="its title, when that matters")),
        revises=(str | None, Field(default=None, description="an artifact of this chat to change, e.g. art1; `brief` "
                                                             "then says what changes")))

    async def make_artifact(kind: str, brief: str, runtime: Runtime, sources: list[str] | None = None,
                            title: str | None = None, revises: str | None = None) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        try:
            before = _earlier(ctx, revises) if revises else None
            refs = _sources(ctx, sources or [])
            if not refs and before is None and (held := _held(ctx)):
                raise ArtifactError("say what it is made from", fix=f"name in `sources` what it needs of: {held}")
            made_from = [as_held(before, ref) for ref in before.args.get("sources") or []] if before else []
            order = Order(artifacts.kind(kind), brief, refs or made_from, title,
                          artifacts.spec_of(ctx, before) if before else None, _beside(runtime))
            result = await artifacts.make(ctx, order, revises=before)
        except KeystoneError as exc:
            return refused(f"Not made: {exc.advice}")
        spec, code = artifacts.spec_of(ctx, result) or {}, artifacts.code_of(result)
        inside = _contents({name: value for name, value in spec.items() if name not in code})
        return view_of(ctx, result, note="The files go out with your answer by themselves: say what they show, not "
                                         f"where they are. Its title is {{{result.id}.title}}."
                                         + (f" All it was made to hold: {inside}. What your brief asked for and this "
                                            "does not show is not in the file: do not say it is." if inside else ""))

    about = "\n".join(f"- {name}: {kind.about}" for name, kind in artifacts.kinds.items())
    return own_tool(make_artifact, schema=args, holds=True, long={"kind": ["slides", "workbook"]}, description=(
        "Make a file for the person from held results. Get the data first. Make one only when the person "
        f"asks for a file, or a kind of file, or for something to send or print. Kinds:\n{about}"))
