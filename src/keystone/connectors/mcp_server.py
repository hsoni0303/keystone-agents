"""A person's own account at an MCP server (`mcp.<name>.sign_in`): the server says where people sign in, and that page
is looked up each time somebody does (RFC 9728, then RFC 8414 or OpenID Connect), as the MCP specification asks.

What a server names is not trusted: addresses are https and not on a private network, a description that calls itself by
another name is refused, and a token is asked for this server alone (RFC 8707)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from keystone.connectors.protocols import Access, Connector, Discovered, OAuth
from keystone.core.connectors import ConnectorError, ExpiredError
from keystone.core.errors import PermissionDeniedError, require_extra
from keystone.core.http import GuardedTransport, bearer, client, origin, refused_with, this_machine
from keystone.mcp.config import McpServerConfig, SignInConfig

HELLO = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "keystone", "version": "1"}}}
SPEAKS = {"Accept": "application/json, text/event-stream"}


class Asked(BaseModel):
    """What the server says when nobody is signed in."""

    metadata: str | None = None
    scope: str | None = None


class Service(BaseModel):
    """What a sign-in service says of itself (RFC 8414), as far as it matters here. Its name is compared letter by
    letter, so nothing here is made into another form of the same address."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None = None
    revocation_endpoint: str | None = None
    scopes_supported: list[str] = []
    token_endpoint_auth_methods_supported: list[str] = ["client_secret_basic"]
    code_challenge_methods_supported: list[str] = []
    client_id_metadata_document_supported: bool = False
    authorization_response_iss_parameter_supported: bool = False


class Resource(BaseModel):
    """What the server says of itself (RFC 9728)."""

    resource: str
    authorization_servers: list[str] = []
    scopes_supported: list[str] = []


class Outward(httpx.AsyncBaseTransport):
    """Requests to the servers the project names go out as they are. All others were named by a server: they need https
    and a public address."""

    def __init__(self, ours: Iterable[str], inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._ours = {origin(url) for url in ours}
        self._inner = inner or httpx.AsyncHTTPTransport(retries=2)
        self._guarded = GuardedTransport(self._inner)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if origin(str(request.url)) in self._ours:
            return await self._inner.handle_async_request(request)
        if request.url.scheme != "https":
            raise PermissionDeniedError(f"{request.url.host} is not reached by https")
        return await self._guarded.handle_async_request(request)


class McpServer(Connector):
    """`transport`: what its calls go over, for tests."""

    offers = ("tools",)
    sends = False
    sign_in = Discovered()

    def __init__(self, name: str, config: McpServerConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        require_extra("mcp", "mcp")
        self.name, self.url, self.how = name, config.url, config.sign_in or SignInConfig()
        self.ours = [config.url, *([self.how.issuer] if self.how.issuer else [])]
        self.transport = Outward(self.ours, transport)

    async def account(self, access: Access) -> str:
        """A server doesn't say whose token it is: the account goes by the server's name. Tried with a greeting."""
        async with client(follow=False, transport=self.transport) as http:
            try:
                known = bearer(access.token)
                async with http.stream("POST", self.url, json=HELLO, headers={**SPEAKS, **known}) as said:
                    if said.status_code == httpx.codes.UNAUTHORIZED:
                        raise ExpiredError
                    said.raise_for_status()
            except httpx.HTTPError as exc:
                raise ConnectorError(f"{self.name} gave no answer to the sign-in ({refused_with(exc)})",
                                     fix="try again later") from None
        return self.name

    async def page(self, redirect_url: str) -> OAuth:
        async with client(follow=False, transport=self.transport) as http:
            try:
                return await self._page(http, redirect_url)
            except PermissionDeniedError as exc:
                raise ConnectorError(f"{self.name} names a sign-in service that isn't asked: {exc.message}",
                                     fix="if it is yours, name it under sign_in.issuer") from exc
            except httpx.HTTPError as exc:
                raise ConnectorError(f"no sign-in page of {self.name} was found ({refused_with(exc)})",
                                     fix="try again later") from exc

    async def _page(self, http: httpx.AsyncClient, redirect_url: str) -> OAuth:
        asked = await self._asked(http)
        resource = await self._resource(http, asked)
        service = await self._service(http, resource)
        if "S256" not in service.code_challenge_methods_supported:
            raise ConnectorError(f"the sign-in service of {self.name} doesn't say that it checks who comes back (PKCE)")
        for address in (service.authorization_endpoint, service.token_endpoint):
            self._safe(address)
        scopes = self.how.scopes or (asked.scope or "").split() or resource.scopes_supported
        if scopes and "offline_access" in service.scopes_supported:
            scopes = [*scopes, "offline_access"]
        scopes = list(dict.fromkeys(scopes))
        known = await self._client(http, service, redirect_url, scopes)
        methods = service.token_endpoint_auth_methods_supported
        return OAuth(authorize_url=service.authorization_endpoint, token_url=service.token_endpoint,
                     client_id=known[0], client_secret=known[1], revoke_url=service.revocation_endpoint,
                     scopes={"tools": ()}, base_scopes=tuple(scopes), issuer=service.issuer,
                     names_issuer=service.authorization_response_iss_parameter_supported, resource=resource.resource,
                     secret_in_header="client_secret_post" not in methods)

    def _safe(self, address: str) -> None:
        """Whether a person, or a secret, may be sent there."""
        url = httpx.URL(address)
        if url.scheme != "https" and not (url.scheme == "http" and this_machine(url.host)
                                          and origin(address) in map(origin, self.ours)):
            raise PermissionDeniedError(f"{url.host or address[:80]} is not reached by https")

    async def _asked(self, http: httpx.AsyncClient) -> Asked:
        """Greeted by nobody in particular, it says where to sign in and what for."""
        from mcp.client.auth.utils import extract_resource_metadata_from_www_auth, extract_scope_from_www_auth

        async with http.stream("POST", self.url, json=HELLO, headers=SPEAKS) as said:
            return Asked(metadata=extract_resource_metadata_from_www_auth(said),
                         scope=extract_scope_from_www_auth(said))

    async def _resource(self, http: httpx.AsyncClient, asked: Asked) -> Resource:
        from mcp.client.auth.utils import build_protected_resource_metadata_discovery_urls
        from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url

        for url in build_protected_resource_metadata_discovery_urls(asked.metadata, self.url):
            found = await _described(http, url, Resource)
            if found is None:
                continue
            if not check_resource_allowed(resource_url_from_server_url(self.url), found.resource):
                raise ConnectorError(f"{self.name} describes itself as {found.resource[:120]}, which is another server",
                                     fix=f"if it has moved there, set mcp.{self.name}.url to that")
            return found
        return Resource(resource=resource_url_from_server_url(self.url))

    async def _service(self, http: httpx.AsyncClient, resource: Resource) -> Service:
        """The one the project names, or the first the server does. Servers from before 2025-06-18 name none and answer
        for it themselves."""
        from mcp.client.auth.utils import build_oauth_authorization_server_metadata_discovery_urls

        named = resource.authorization_servers
        if self.how.issuer and named and self.how.issuer.rstrip("/") not in {n.rstrip("/") for n in named}:
            raise ConnectorError(f"{self.name} now names another sign-in service than the one in sign_in.issuer")
        issuer = self.how.issuer or (named[0] if named else None)
        for url in build_oauth_authorization_server_metadata_discovery_urls(issuer, self.url):
            found = await _described(http, url, Service)
            if found is None:
                continue
            itself = found.issuer.rstrip("/") == issuer.rstrip("/") if issuer else \
                origin(found.issuer) == origin(self.url)
            if not itself:  # or a code meant for that service could be led to this one
                raise ConnectorError(f"the sign-in service of {self.name} calls itself {found.issuer[:120]}, and that "
                                     "is another one")
            return found
        raise ConnectorError(f"{self.name} doesn't say where people sign in",
                             fix="if it takes a token of yours for everybody, give it under `headers`")

    async def _client(self, http: httpx.AsyncClient, service: Service, redirect_url: str, scopes: list[str]
                      ) -> tuple[str, SecretStr | None]:
        """Who we are to the service: what the project registered there, a page about us where it reads one, or else a
        registration made now."""
        given = self.how.client_id
        if given and (not given.startswith("https://") or service.client_id_metadata_document_supported):
            return given, self.how.client_secret
        if service.registration_endpoint is None:
            raise ConnectorError(f"the sign-in service of {self.name} has to know this app first",
                                 fix=f"register it there with {redirect_url} and set mcp.{self.name}.sign_in.client_id")
        self._safe(service.registration_endpoint)
        can = service.token_endpoint_auth_methods_supported
        method = next((m for m in ("none", "client_secret_post") if m in can), "client_secret_basic")
        answer = await http.post(service.registration_endpoint, json={
            "client_name": self.how.client_name, "redirect_uris": [redirect_url], "response_types": ["code"],
            "grant_types": ["authorization_code", "refresh_token"], "token_endpoint_auth_method": method,
            **({"scope": " ".join(scopes)} if scopes else {})})
        said = _object(answer)
        if not answer.is_success or not isinstance(said.get("client_id"), str):
            raise ConnectorError(f"the sign-in service of {self.name} didn't register this app "
                                 f"({str(said.get('error', answer.status_code))[:80]})",
                                 fix=f"register it there yourself and set mcp.{self.name}.sign_in.client_id")
        secret = said.get("client_secret")
        return said["client_id"], SecretStr(secret) if isinstance(secret, str) and secret else None


def _object(answer: httpx.Response) -> Mapping[str, Any]:
    try:
        said = answer.json()
    except ValueError:
        return {}
    return said if isinstance(said, dict) else {}


async def _described[D: BaseModel](http: httpx.AsyncClient, url: str, kind: type[D]) -> D | None:
    """What stands at one of the places where such a description may be; None: it isn't there."""
    answer = await http.get(url, headers={"Accept": "application/json"})
    if answer.status_code != httpx.codes.OK:
        return None
    try:
        return kind.model_validate({k: v for k, v in _object(answer).items() if v is not None})
    except ValidationError:
        return None
