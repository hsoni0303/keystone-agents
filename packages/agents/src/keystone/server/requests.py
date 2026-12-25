"""Requests over HTTP: `GET /requests` lists the caller's own and those waiting for them; one of them, with what the
caller may do with it now (`can`); and each step a person takes. A request that isn't the caller's to see is not there
(404), whatever its id."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.core import requests as core
from keystone.core.principal import Principal, public_thread
from keystone.core.requests import rules
from keystone.server.capabilities import REQUESTS, requires
from keystone.server.errors import Refused, refuse_with
from keystone.server.paging import Paged
from keystone.storage.requests import Show

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.agents.requests import Requests

Asker = Annotated[Principal, Depends(requires(REQUESTS))]
LONGEST_NOTE = 4_000


class Changes(core.Edit):
    version: int | None = None


class Seen(BaseModel):
    version: int
    """The request's `version` as the person read it."""
    note: str = ""


class Sending(BaseModel):
    version: int | None = None


class Note(BaseModel):
    note: str = ""


class Recorded(BaseModel):
    reference: str = ""
    note: str = ""


def _shown(book: Requests, request: core.Request, person: Principal) -> dict[str, Any]:
    """The request as this person sees it: each field with its label, the totals, and what they can do."""
    kind = book.kinds.get(request.kind)
    names = dict.fromkeys([*request.fields, *(n for line in request.lines for n in line.values)])
    mine = rules.owns(request, person)
    chat = public_thread(request.thread) if mine and request.thread else None
    return request.model_dump(mode="json", exclude={"thread", "workspace"}) | {
        "labels": {n: kind.label_of(n) if kind else n for n in names}, "mine": mine, "thread_id": chat,
        "totals": {n: v.model_dump(mode="json") for n, v in book.totals(request).items()},
        "record_label": kind.record.label if kind else None, "can": rules.allowed(request, person)}


def _summary(book: Requests, request: core.Request, person: Principal) -> dict[str, Any]:
    whole = _shown(book, request, person)
    return {name: whole[name] for name in ("id", "kind", "label", "title", "status", "version", "owner", "approver",
                                           "decided_by", "mine", "can", "totals", "created_at", "updated_at")
            } | {"lines": len(request.included()), "outcome": request.outcome.verdict if request.outcome else None}


def request_routes(app: FastAPI, keystone: Keystone) -> None:
    book = keystone.requests
    refuse_with(app, 422, core.RequestError)
    refuse_with(app, 409, core.RequestStateError, core.RequestChangedError)

    @app.get("/requests")
    async def listed(person: Asker, page: Paged, show: Show = "all", status: core.Status | None = None
                     ) -> dict[str, Any]:
        found, more = await page.of(partial(book.page, person, show, status=status), lambda r: (r.updated_at, r.id))
        return {"requests": [_summary(book, r, person) for r in found], "next": more}

    @app.get("/requests/{id}")
    async def one(id: str, person: Asker) -> dict[str, Any]:
        return _shown(book, await book.get(person, id), person)

    @app.get("/requests/{id}/approvers")
    async def approvers(id: str, person: Asker) -> dict[str, Any]:
        """Whom the request may be addressed to; `people` is null when the project has no directory to ask."""
        found = await book.approvers(person, id)
        request = await book.get(person, id)
        return {"roles": request.roles, "people": None if found is None else [c.model_dump() for c in found]}

    _step_routes(app, book)


def _step_routes(app: FastAPI, book: Requests) -> None:
    """What a person does with a request."""

    @app.patch("/requests/{id}")
    async def edit(id: str, body: Changes, person: Asker) -> dict[str, Any]:
        _short(body.reason, body.title)
        asked = core.Edit.model_validate(body.model_dump(exclude={"version"}, exclude_unset=True))
        return _shown(book, await book.edit(person, id, asked, version=body.version), person)

    @app.post("/requests/{id}/send")
    async def send(id: str, person: Asker, body: Sending | None = None) -> dict[str, Any]:
        return _shown(book, await book.send(person, id, version=body.version if body else None), person)

    @app.post("/requests/{id}/withdraw")
    async def withdraw(id: str, person: Asker, body: Note | None = None) -> dict[str, Any]:
        note = body.note if body else ""
        _short(note)
        return _shown(book, await book.withdraw(person, id, note), person)

    @app.post("/requests/{id}/discard")
    async def discard(id: str, person: Asker) -> dict[str, Any]:
        return _shown(book, await book.discard(person, id), person)

    @app.post("/requests/{id}/approve")
    async def approve(id: str, body: Seen, person: Asker) -> dict[str, Any]:
        _short(body.note)
        return _shown(book, await book.approve(person, id, body.version, body.note), person)

    @app.post("/requests/{id}/send-back")
    async def send_back(id: str, body: Seen, person: Asker) -> dict[str, Any]:
        _short(body.note)
        return _shown(book, await book.send_back(person, id, body.version, body.note), person)

    @app.post("/requests/{id}/record")
    async def record(id: str, person: Asker, body: Recorded | None = None) -> dict[str, Any]:
        body = body or Recorded()
        _short(body.reference, body.note)
        return _shown(book, await book.record(person, id, body.reference, body.note), person)


def _short(*texts: str | None) -> None:
    if any(len(text) > LONGEST_NOTE for text in texts if text):
        raise Refused(422, "request.too_long", f"a text may have {LONGEST_NOTE:,} characters")
