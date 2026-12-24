"""People's own accounts and what waits to go out from them, each only for its person: `GET /connectors`,
`GET/POST /connections`, `POST /connections/finish`, `DELETE /connections/{id}`, and `GET /outbox`,
`GET/PATCH /outbox/{id}`, `POST /outbox/{id}/send`, `POST /outbox/{id}/discard`. The send route is the one place from
which a mail or an invitation leaves."""

from __future__ import annotations

from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel

from keystone.connectors import Connectors, Fields
from keystone.connectors.accounts import shown as shown_connection
from keystone.core.connectors import ConnectorError, Draft, MailContent
from keystone.core.principal import Principal, public_thread
from keystone.core.strict import Strict
from keystone.server.auth import Person
from keystone.server.capabilities import ACCOUNTS, features_on, own_accounts, require
from keystone.server.errors import refuse_with
from keystone.server.paging import Paged

if TYPE_CHECKING:
    from keystone.agents import Keystone


async def _with_accounts(request: Request, principal: Person) -> Principal:
    """The caller, where there is an account they may connect."""
    await request.app.state.keystone.refresh()
    require(request.app, ACCOUNTS, principal)
    return principal


Owner = Annotated[Principal, Depends(_with_accounts)]


class Connect(BaseModel):
    provider: str
    connection: str | None = None
    """The connection that is connected again."""
    fields: dict[str, str] | None = None
    """What the person typed, for a provider without a sign-in page of its own."""


class Answer(BaseModel):
    """What the provider sent back with the person."""

    state: str
    code: str | None = None
    iss: str | None = None
    error: str | None = None


class Edit(Strict):
    """Only what is given is changed; a mail has the first of these, an event the rest. `attachments`: the names of the
    files that stay."""

    to: list[str] | None = None
    cc: list[str] | None = None
    subject: str | None = None
    body: str | None = None
    attachments: list[str] | None = None
    title: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    place: str | None = None
    note: str | None = None
    guests: list[str] | None = None


class Send(BaseModel):
    digest: str
    """Of the draft the person is looking at."""


def shown(draft: Draft) -> dict[str, Any]:
    """The draft as its person sees it, with the digest that sending it names."""
    known = {p.casefold() for p in draft.content.people}
    hidden = {"owner", "generation", "known", "thread", "run_id", "claimed_at"}
    return draft.model_dump(mode="json", exclude=hidden) | {
        "state": draft.now, "digest": draft.digest, "thread_id": public_thread(draft.thread) if draft.thread else None,
        "suggested": [p for p in draft.suggested if p.casefold() not in known]}


def connector_routes(app: FastAPI, keystone: Keystone) -> None:
    """`Connectors` made for the Keystone before are used."""
    connectors: Connectors = keystone.service("connectors", Connectors)
    refuse_with(app, 422, ConnectorError)
    _account_routes(app, connectors)
    _outbox_routes(app, connectors)


def _account_routes(app: FastAPI, connectors: Connectors) -> None:
    accounts = connectors.accounts

    def kinds(person: Principal) -> list[str]:
        return own_accounts(connectors.keystone, features_on(connectors.keystone, app.state.config, person))

    def may_connect(person: Principal, provider: str | None = None) -> str:
        if person.channel not in connectors.config.send_from:
            raise ConnectorError(f"no account is connected from {person.channel}", fix="connect it in the app itself")
        if provider in connectors.providers and provider not in kinds(person):
            raise ConnectorError(f"{provider} is not for you to connect")
        return person.hashed_id()

    @app.get("/connectors")
    async def providers(person: Owner) -> dict[str, Any]:
        """The kinds of account that can be connected here, and what each asks for."""
        return {"connectors": [{
            "provider": name, "offers": list(one.offers), "sends": one.sends,
            "sign_in": "fields" if isinstance(one.sign_in, Fields) else "page",
            "fields": one.sign_in.fields if isinstance(one.sign_in, Fields) else {}}
            for name, one in connectors.providers.items() if name in kinds(person)]}

    @app.get("/connections")
    async def connected(person: Owner) -> dict[str, Any]:
        return {"connections": [shown_connection(c) for c in await accounts.all(person.hashed_id())]}

    @app.post("/connections")
    async def connect(body: Connect, person: Owner) -> dict[str, Any]:
        """The address of the sign-in page to send the person to, or the connection when they typed what it needs."""
        owner = may_connect(person, body.provider)
        if body.fields is None:
            return {"authorize_url": await accounts.begin(owner, body.provider, body.connection)}
        return {"connection": shown_connection(await accounts.connect(owner, body.provider, body.fields,
                                                                      body.connection))}

    @app.post("/connections/finish")
    async def finish(body: Answer, person: Owner) -> dict[str, Any]:
        """Back from the sign-in page: your page at `connectors.redirect_url` passes on what stands in its address."""
        return {"connection": shown_connection(await accounts.finish(may_connect(person),
                                                                     body.model_dump(exclude_none=True)))}

    @app.delete("/connections/{id}")
    async def disconnect(id: str, person: Owner) -> dict[str, bool]:
        """`provider_told`: whether the provider was told that it is over; if not, the person can end it there."""
        return {"disconnected": True, "provider_told": await accounts.disconnect(person.hashed_id(), id)}


def _outbox_routes(app: FastAPI, connectors: Connectors) -> None:
    outbox = connectors.outbox

    @app.get("/outbox")
    async def drafts(person: Owner, page: Paged, show: Literal["waiting", "over"] = "waiting") -> dict[str, Any]:
        """What waits for the person: drafts, and what wasn't sent for certain; or what was sent or discarded."""
        found, more = await page.of(partial(outbox.page, person, waiting=show == "waiting"),
                                    lambda d: (d.changed_at, d.id))
        return {"drafts": [shown(d) for d in found], "next": more}

    @app.get("/outbox/{id}")
    async def one(id: str, person: Owner) -> dict[str, Any]:
        return shown(await outbox.get(person, id))

    @app.patch("/outbox/{id}")
    async def edit(id: str, body: Edit, person: Owner) -> dict[str, Any]:
        """Change it, or save it as it is once it has become too old to send. Its digest changes with it."""
        changes = body.model_dump(exclude_unset=True, exclude_none=True)
        if "attachments" in changes:
            content = (await outbox.get(person, id)).content
            there = content.attachments if isinstance(content, MailContent) else ()
            changes["attachments"] = [a.model_dump() for a in there if a.name in changes["attachments"]]
        return shown(await outbox.edit(person, id, changes))

    @app.post("/outbox/{id}/send")
    async def send(id: str, body: Send, person: Owner) -> dict[str, Any]:
        """Send the very draft the person saw, once. Look at `state` for what came of it: `sent`, `failed` (nothing went
        out: it may be sent again) or `unknown` (it isn't sent again; `outcome` says where to look)."""
        return shown(await outbox.send(person, id, body.digest))

    @app.post("/outbox/{id}/discard")
    async def discard(id: str, person: Owner) -> dict[str, Any]:
        return shown(await outbox.discard(person, id))
