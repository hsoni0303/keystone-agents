"""The requests of a Keystone (`ks.requests`): agents draft them, people send, approve and carry them out. Every method
but the drafting ones takes the person who acts, from your sign-in."""

from __future__ import annotations

import inspect
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from pydantic import Field

from keystone.core.background import Background
from keystone.core.check import using
from keystone.core.display import Display
from keystone.core.errors import NotFoundError, Problem
from keystone.core.features import Features
from keystone.core.pack import Pack
from keystone.core.plugins import ImplSpec, build_impl
from keystone.core.principal import Principal
from keystone.core.requests import (
    Colleague,
    Edit,
    NotYoursError,
    Outcome,
    Reading,
    Request,
    RequestError,
    RequestKind,
    Status,
    Step,
    Value,
    rules,
)
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec
from keystone.core.strict import Strict
from keystone.storage import RequestsHere, RequestStore
from keystone.storage.requests import Show
from keystone.storage.shared import Place
from keystone.tools.requests import NAME, OF_CHAT

log = logging.getLogger("keystone.requests")

Directory = Callable[[Principal, Sequence[str]], Awaitable[Sequence[Colleague]]]
"""(the one who asks, roles) -> the colleagues who hold one of them."""
Notify = Callable[[Request, Step], Any]


class RequestsConfig(Strict):

    notify: ImplSpec | None = Field(default=None, description=(
        "`{impl: pkg.mod:make}`: `make()` gives what is called with a request and its newest step, after each step a "
        "person took: send mail from there"))
    directory: ImplSpec | None = Field(default=None, description=(
        "`{impl: pkg.mod:make}`: `make()` gives an async function (person, roles) -> the colleagues who hold one of "
        "these roles. The one a request is addressed to must then be among them"))


class Requests:
    def __init__(self, pack: Pack | None, display: Display, config: RequestsConfig,
                 ready: Callable[[], Awaitable[None]]) -> None:
        """`ready` opens what the requests are kept in."""
        self.kinds: dict[str, RequestKind] = dict(pack.requests.kinds) if pack is not None else {}
        self.reading = Reading(display, pack.data_rules.masters if pack is not None else {})
        self.store: RequestStore = RequestsHere()
        self.directory: Directory | None = build_impl(config.directory) if config.directory else None
        self.notify: Notify | None = build_impl(config.notify) if config.notify else None
        self.on_step: list[Callable[[Request, Principal], Awaitable[None]]] = []
        """Each called with a request after a person did something with it (its last step), and that person."""
        self._ready = ready
        self._telling = Background()

    def kind_of(self, request: Request) -> RequestKind:
        found = self.kinds.get(request.kind)
        if found is None:
            raise RequestError(f"there is no kind of request '{request.kind}' any more", fix="discard it")
        return found

    def totals(self, request: Request) -> dict[str, Value]:
        kind = self.kinds.get(request.kind)
        return self.reading.totals(kind, request.included()) if kind is not None else {}

    # what agents do, on their person's question

    async def draft(self, request: Request) -> Request:
        """Keep a draft. The same call run again finds the one it made."""
        if await self.store.add(request):
            return request
        there = await self.store.get(request.id)
        if there is not None and there.reason == request.reason and there.lines == request.lines:
            return there
        request = request.model_copy(update={"id": "rq" + uuid.uuid4().hex[:20]})
        await self.store.add(request)
        return request

    async def redraft(self, id: str, rule: Callable[[Request], Request]) -> Request:
        return await self._change(id, rule)

    async def note_chat(self, ctx: RunContext) -> None:
        """Tell a new question where the requests of its chat stand."""
        if self.kinds and ctx.thread_id is not None:
            ctx.services[OF_CHAT] = await self.store.of_chat(ctx.thread_id)

    # what people do

    async def page(self, person: Principal, show: Show = "all", *, status: Status | None = None, limit: int = 50,
                   after: Place | None = None) -> list[Request]:
        await self._ready()
        return await self.store.page(person, show, status=status, limit=limit, after=after)

    async def get(self, person: Principal, id: str) -> Request:
        await self._ready()
        found = await self.store.get(id)
        if found is None or not rules.visible(found, person):
            raise NotFoundError(f"no request '{id}'")
        return found

    async def held(self, id: str) -> Request | None:
        """For code that goes on with a request by itself, whoever may see it."""
        await self._ready()
        return await self.store.get(id)

    async def looked_back(self, id: str, outcome: Outcome) -> None:
        """Write on it whether it worked. For its people it is no other request than before: its version stays."""
        await self._change(id, lambda r: r.model_copy(update={"outcome": outcome}))

    async def approvers(self, person: Principal, id: str) -> list[Colleague] | None:
        """Whom its owner may address it to; None when there is no directory to ask."""
        request = await self.get(person, id)
        if not rules.owns(request, person):
            raise NotYoursError("only the one who asks can address it")
        return await self.deciders(request, person)

    async def edit(self, person: Principal, id: str, asked: Edit | Mapping[str, Any], *, version: int | None = None
                   ) -> Request:
        asked = asked if isinstance(asked, Edit) else Edit.model_validate(dict(asked))
        named = await self._named(await self.get(person, id), person, asked.approver) if asked.approver else None
        return await self._change(id, lambda r: rules.edit(r, person, asked, self.kind_of(r), self.reading, named,
                                                           version))

    async def send(self, person: Principal, id: str, *, version: int | None = None) -> Request:
        request = await self.get(person, id)
        if request.approver is not None and rules.owns(request, person):
            await self._named(request, person, request.approver.user_id)
        return await self._told(id, person, lambda r: rules.send(r, person, self.kind_of(r), version))

    async def withdraw(self, person: Principal, id: str, note: str = "") -> Request:
        return await self._told(id, person, lambda r: rules.withdraw(r, person, note))

    async def discard(self, person: Principal, id: str) -> Request:
        return await self._told(id, person, lambda r: rules.discard(r, person))

    async def approve(self, person: Principal, id: str, version: int, note: str = "") -> Request:
        """`version` is the one the person read."""
        return await self._told(id, person, lambda r: rules.approve(r, person, version, note))

    async def send_back(self, person: Principal, id: str, version: int, note: str) -> Request:
        return await self._told(id, person, lambda r: rules.send_back(r, person, version, note))

    async def record(self, person: Principal, id: str, written: str = "", note: str = "") -> Request:
        """It was carried out: the order's number, say."""
        return await self._told(id, person, lambda r: rules.record(r, person, self.kinds.get(r.kind), written, note))

    async def _change(self, id: str, rule: Callable[[Request], Request]) -> Request:
        await self._ready()
        changed = await self.store.change(id, rule)
        if changed is None:
            raise NotFoundError(f"no request '{id}'")
        return changed

    async def _told(self, id: str, person: Principal, rule: Callable[[Request], Request]) -> Request:
        changed = await self._change(id, rule)
        for tell in self.on_step:
            await tell(changed, person)
        if self.notify is not None:
            self._telling.start(self._tell(self.notify, changed))
        return changed

    async def _tell(self, notify: Notify, request: Request) -> None:
        try:
            told = notify(request, request.steps[-1])
            if inspect.isawaitable(told):
                await told
        except Exception:
            log.exception("nobody was told of a step of request %s", request.id)

    async def close(self) -> None:
        """Wait for what is still being told."""
        await self._telling.settled()

    async def deciders(self, request: Request, person: Principal) -> list[Colleague] | None:
        """Who may decide on this person's request; None when there is no directory to ask."""
        if self.directory is None:
            return None
        kind = self.kind_of(request)
        found = {c.user_id: c for c in await self.directory(person, kind.approvers.roles)}
        found |= {p: Colleague(user_id=p) for p in kind.approvers.people if p not in found}
        return [c for c in found.values() if c.user_id != person.user_id]

    async def _named(self, request: Request, person: Principal, user_id: str) -> Colleague:
        """The colleague a request is addressed to. Without a directory, whether they may decide shows when they do."""
        deciders = await self.deciders(request, person)
        if deciders is None or user_id == person.user_id:
            return Colleague(user_id=user_id)
        named = next((c for c in deciders if c.user_id == user_id), None)
        if named is None:
            raise RequestError(f"'{user_id}' may not approve a {request.label}", fix="name one of its approvers")
        return named


def request_problems(agents: Mapping[str, AgentSpec], pack: Pack | None, features: Features) -> list[Problem]:
    names = using(NAME, agents)
    if not names or not features.requests or (pack is not None and pack.requests.kinds):
        return []
    return [Problem(code="requests.no_kinds", message=f"{names} use {NAME}, and there is no kind of request",
                    fix="describe one in the pack's requests.yaml")]
