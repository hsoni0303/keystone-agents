"""Who sends an A2A request. Two things must hold: the calling app is known by its key, and the person it asks for is
known by their own token, which the server's auth provider reads as it does for every other route. The agent then works
as that person. A cookie, or a header that only claims who somebody is, never counts here."""

from __future__ import annotations

import hmac
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from keystone.a2a.card import CALLER_HEADER
from keystone.a2a.config import A2AConfig
from keystone.a2a.records import ANYONE, Asker
from keystone.core.principal import ROLES_HEADER, USER_HEADER, Principal
from keystone.server.capabilities import CHAT, OTHER_AGENTS, require
from keystone.server.errors import Refused, say_no

if TYPE_CHECKING:
    from keystone.server.a2a.desk import Desk

LEFT_OUT = frozenset(name.lower().encode() for name in ("cookie", USER_HEADER, ROLES_HEADER, CALLER_HEADER))
"""Headers the auth provider doesn't see here."""


@dataclass(frozen=True)
class Call:
    """One request: for whom, from which app, and the address it came to."""

    principal: Principal
    asker: Asker
    base: str


def known_caller(config: A2AConfig, agent: str, key: str | None) -> str:
    """The caller's name by its key. Every key is compared, in the same time whether it is near or far off."""
    given, name = (key or "").encode(), None
    for caller, settings in config.callers_of(agent).items():
        if hmac.compare_digest(settings.key.get_secret_value().encode(), given):
            name = caller
    if name is None and (config.require_caller or key):
        raise Refused(403, "a2a.unknown_caller", "this server does not know your app",
                      fix=f"send the key it knows your app by, in {CALLER_HEADER}")
    return name or ANYONE


async def call_from(desk: Desk, request: Request) -> Call:
    caller = known_caller(desk.config, desk.agent, request.headers.get(CALLER_HEADER))
    if not re.match(r"bearer \S", request.headers.get("authorization", ""), re.IGNORECASE):
        raise Refused(401, "a2a.no_person", "nothing says who asks", headers={"WWW-Authenticate": "Bearer"},
                      fix="send the token of the person who asks: Authorization: Bearer <token>")
    plain = Request({**request.scope, "headers": [h for h in request.scope["headers"] if h[0] not in LEFT_OUT]})
    person = (await desk.app.state.auth.principal(plain)).model_copy(update={"channel": OTHER_AGENTS})
    await desk.app.state.pace.ask(person)
    for feature in (CHAT, OTHER_AGENTS):
        require(desk.app, feature, person)
    await desk.keystone.open()
    return Call(person, Asker(person.hashed_id(), caller, desk.agent), desk.base(request))


class Door:
    """ASGI middleware before a served agent's routes: past it, `scope["state"]["call"]` says who asks."""

    def __init__(self, app: ASGIApp, desk: Desk) -> None:
        self.app = app
        self.desk = desk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            try:
                scope.setdefault("state", {})["call"] = await call_from(self.desk, Request(scope))
            except HTTPException as exc:
                await (await say_no(Request(scope), exc))(scope, receive, send)
                return
        await self.app(scope, receive, send)


def call_of(connection: HTTPConnection) -> Call:
    call: Call = connection.scope["state"]["call"]
    return call
