"""Who is calling: an auth provider turns a request into a principal. The principal always comes from here, never
from a model or a request body (G14). Bring your own with `server.auth: {impl: pkg.mod:Provider}`."""

from __future__ import annotations

from collections.abc import Sequence
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Annotated, Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

from fastapi import Depends, Request
from pydantic import SecretStr
from starlette.requests import HTTPConnection

from keystone.core.plugins import build_impl
from keystone.core.principal import ROLES_HEADER, USER_HEADER, Principal, person_of
from keystone.server.config import ServerConfig
from keystone.server.errors import Refused


@runtime_checkable
class AuthProvider(Protocol):
    """A provider may also have `async again(person) -> Principal | None`: the person of a question that starts or
    goes on without a request of theirs (it waited in a queue, or its server stopped), with a fresh token; None when
    they must sign in. Without it such a question goes on only if the person came without a token: tokens are never
    stored."""

    async def principal(self, request: Request) -> Principal:
        """The person behind the request; raise `HTTPException(401)` when there is none."""
        ...


class DevAuth:
    """For development only: the caller says who they are (`x-keystone-user`, `x-keystone-roles`), and a bearer
    token, if sent, is passed on as the person's own token for the sources they read.

    Any website can have a browser on this machine send requests here, or give this machine's address a name of its
    own, and would be believed too. So a request must be sent to an address or a local name, and one that a page sends
    must come from this machine, this server or one of `origins`."""

    def __init__(self, default_user: str | None = "dev", *, origins: Sequence[str] = ()) -> None:
        self.default_user = default_user
        self.origins = origins

    def _refuse_strangers(self, request: Request) -> None:
        host = request.url.hostname or ""
        known = {urlsplit(one).hostname for one in self.origins}
        if _address(host) is None and "." in host.removesuffix(".localhost") and host not in known:
            raise Refused(403, "auth.not_local", f"`server.auth: dev` doesn't answer under the name {host}",
                          fix="use localhost or the machine's address, or set server.auth to a provider of yours")
        if not from_here(request, self.origins) and not _is_this_machine(request.headers["origin"]):
            raise Refused(403, "auth.not_local", f"a page of {request.headers['origin']} may not ask here",
                          fix="add it to server.cors_origins if it is your front end")

    async def principal(self, request: Request) -> Principal:
        self._refuse_strangers(request)
        user = request.headers.get(USER_HEADER) or self.default_user
        if not user:
            raise Refused(401, "auth.no_person", "nobody is signed in", fix=f"say who you are with {USER_HEADER}")
        roles = frozenset(r.strip() for r in request.headers.get(ROLES_HEADER, "").split(",") if r.strip())
        auth = request.headers.get("authorization", "")
        token = SecretStr(auth[7:].strip()) if auth.lower().startswith("bearer ") else None
        return Principal(user_id=user, roles=roles, token=token, channel="web")


def from_here(request: HTTPConnection, origins: Sequence[str]) -> bool:
    """Whether the page that asks is one of ours: a browser lets any page try, and says which it is. An app that is no
    browser says nothing."""
    origin = request.headers.get("origin")
    return (origin is None or "*" in origins or origin in origins
            or urlsplit(origin).netloc == request.headers.get("host"))


def _address(host: str) -> IPv4Address | IPv6Address | None:
    try:
        return ip_address(host)
    except ValueError:
        return None


def _is_this_machine(origin: str) -> bool:
    host = urlsplit(origin).hostname or ""
    address = _address(host)
    return host == "localhost" or host.endswith(".localhost") or (address is not None and address.is_loopback)


async def person_again(provider: AuthProvider, kept: dict[str, Any]) -> Principal | None:
    """The person a question was kept for; None when they must sign in first."""
    renew = getattr(provider, "again", None)
    if renew is not None:
        found: Principal | None = await renew(Principal.model_validate(kept["person"]))
        return found
    return person_of(kept)


def auth_provider(config: ServerConfig) -> AuthProvider:
    if config.auth == "dev":
        return DevAuth(origins=config.cors_origins)
    found = build_impl(config.auth)
    if not isinstance(found, AuthProvider):
        raise TypeError(f"{config.auth.impl} is not an auth provider (it needs `async principal(request)`)")
    return found


async def who(request: Request) -> Principal:
    """The caller, from the app's auth provider, unless they ask too fast."""
    provider: AuthProvider = request.app.state.auth
    person = await provider.principal(request)
    await request.app.state.pace.ask(person)
    return person


Person = Annotated[Principal, Depends(who)]
