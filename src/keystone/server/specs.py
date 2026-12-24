"""Agents changed over HTTP, by the roles `server.agent_editors` names: what each is and where it comes from, a draft
checked without saving it, a new version, an earlier one brought back, an agent made or taken away. What a draft may
hold is in `keystone.server.drafts`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from pydantic import BaseModel, Field

from keystone.core.errors import ConfigError, NotFoundError, Problem
from keystone.core.principal import Principal
from keystone.core.specdoc import Change, changes, shown_doc, spec_doc
from keystone.core.specs import AgentSpec
from keystone.core.specstore import FILES, SpecChangedError, SpecRefusedError, SpecVersion
from keystone.server.capabilities import AGENT_EDITING, requires
from keystone.server.drafts import read_draft
from keystone.server.errors import Refused, refusal

if TYPE_CHECKING:
    from keystone.agents import Keystone

Editor = Annotated[Principal, Depends(requires(AGENT_EDITING))]
Note = Annotated[str | None, Field(max_length=4_000)]


class Draft(BaseModel):
    name: str
    spec: dict[str, Any]


class Edit(BaseModel):
    spec: dict[str, Any]
    based_on: int = FILES
    """The `version` of the agent as its editor read it; 0 for a new one."""
    note: Note = None


class Back(BaseModel):
    version: int
    based_on: int | None = None
    note: Note = None


def _problem(problem: Problem) -> dict[str, Any]:
    return problem.model_dump(mode="json", exclude={"location"}) | {
        "where": problem.location.path if problem.location else None}


def _summary(keystone: Keystone, name: str) -> dict[str, Any]:
    """Where an agent comes from and which version is in use. `version` is what a change is based on."""
    book = keystone.registry
    edit, spec = book.edits.get(name), keystone.agents.get(name)
    if spec is None and name not in book.aside:
        raise NotFoundError(f"no agent named '{name}'")
    in_use = book.current(name).version if spec is not None else None
    shown = spec or (edit.spec if edit else None)
    return {"name": name, "kind": shown.kind if shown else None, "description": shown.description if shown else "",
            "label": keystone.label(name) if spec is not None else name,
            "source": "database" if name not in book.files else "files" if in_use == FILES else "edited",
            "version": edit.version if edit else FILES, "in_use": in_use,
            "file_changed": spec is not None and book.file_changed(name),
            "changed_at": edit.created_at if edit else None, "changed_by": edit.created_by if edit else None,
            "set_aside": [_problem(p) for p in book.aside.get(name, [])]}


def _why_fixed(spec: AgentSpec) -> str | None:
    """Why an agent can only be changed in code."""
    try:
        spec_doc(spec)
    except ConfigError as exc:
        return "; ".join(p.message for p in exc.problems)
    return None


def _entry(version: SpecVersion, in_use: int | None) -> dict[str, Any]:
    return version.model_dump(mode="json", include={"version", "created_at", "created_by", "note", "restores",
                                                    "unreadable"}) | {"in_use": version.version == in_use}


def _clean(note: str | None) -> str | None:
    return note.replace("\0", "") if note else None


def spec_routes(app: FastAPI, keystone: Keystone) -> None:
    app.add_exception_handler(SpecRefusedError, _refused)
    app.add_exception_handler(SpecChangedError, _refused)
    _read_routes(app, keystone)

    async def draft(name: str, document: dict[str, Any]) -> tuple[AgentSpec | None, list[Problem]]:
        """The agent written, and every reason why it can't be saved."""
        spec, problems = read_draft(keystone, name, document)
        return spec, problems if spec is None else await keystone.problems_with(spec)

    @app.post("/agents/specs/check")
    async def check(body: Draft, _: Editor) -> dict[str, Any]:
        spec, problems = await draft(body.name, body.spec)
        now = keystone.agents.get(body.name)
        differs: list[Change] = changes(now, spec) if now is not None and spec is not None else []
        return {"ok": not problems, "problems": [_problem(p) for p in problems], "changes": differs}

    @app.put("/agents/specs/{name}")
    async def save(name: str, body: Edit, person: Editor) -> dict[str, Any]:
        spec, problems = read_draft(keystone, name, body.spec)
        if spec is None:
            raise SpecRefusedError(f"agent '{name}' was not saved: {len(problems)} problem(s)", problems=problems)
        await keystone.update(spec, by=person.user_id, note=_clean(body.note), based_on=body.based_on)
        return _summary(keystone, name)

    @app.post("/agents/specs/{name}/rollback")
    async def roll_back(name: str, body: Back, person: Editor) -> dict[str, Any]:
        await keystone.roll_back(name, body.version, by=person.user_id, note=_clean(body.note), based_on=body.based_on)
        return _summary(keystone, name)

    @app.delete("/agents/specs/{name}", status_code=204)
    async def delete(name: str, person: Editor, based_on: int | None = None) -> None:
        if name in keystone.registry.files:
            raise Refused(409, "agent.in_files", f"'{name}' is in the project's files: roll it back to version 0 to "
                          "drop its edits, or take it out of the files")
        await keystone.remove(name, by=person.user_id, based_on=based_on)


def _read_routes(app: FastAPI, keystone: Keystone) -> None:
    @app.get("/agents/specs")
    async def listed(_: Editor) -> dict[str, Any]:
        """`lasting`: whether edits outlive the server's process."""
        names = sorted({*keystone.agents, *keystone.registry.aside})
        return {"agents": [_summary(keystone, name) for name in names], "lasting": keystone.storage is not None}

    @app.get("/agents/specs/{name}")
    async def one(name: str, _: Editor, version: int | None = None) -> dict[str, Any]:
        """The agent in use, or one of its versions; `fixed` says why it can only be changed in code."""
        summary = _summary(keystone, name)
        number = version if version is not None else summary["in_use"]
        spec = await keystone.registry.readable(name, summary["version"] if number is None else number)
        return summary | {"spec": shown_doc(spec), "fixed": _why_fixed(spec)}

    @app.get("/agents/specs/{name}/versions")
    async def versions(name: str, _: Editor) -> dict[str, Any]:
        in_use = keystone.registry.current(name).version if name in keystone.agents else None
        return {"versions": [_entry(v, in_use) for v in reversed(await keystone.versions(name))]}

    @app.get("/agents/specs/{name}/compare")
    async def compare(name: str, before: int, after: int, _: Editor) -> dict[str, Any]:
        return {"changes": await keystone.compare(name, before, after)}


async def _refused(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, SpecRefusedError | SpecChangedError)
    status = 409 if isinstance(exc, SpecChangedError) else 422
    return await http_exception_handler(request, refusal(exc, status, problems=[_problem(p) for p in exc.problems]))
