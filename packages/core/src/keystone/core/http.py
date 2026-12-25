"""One HTTP client for every outbound call (web, MCP, A2A, connectors, providers): timeouts, retries on transient
failures, and an SSRF guard for addresses that come from models or outside content."""

from __future__ import annotations

import asyncio
import ipaddress
import random
import socket
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import Context
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import SecretStr

from keystone.core.errors import PermissionDeniedError

RETRY_STATUSES = frozenset({429, 502, 503, 504, 529})
"""Statuses of a server that is busy or out for a moment. 529: "overloaded", as some model providers say it."""
PORTS = {"http": 80, "https": 443}


def trace_headers() -> dict[str, str]:
    """The trace that is running, as W3C's `traceparent` (and `tracestate`), so that what another server does for this
    call is seen in the same trace. Empty when nothing is traced. OpenTelemetry's `baggage` is left out: it may say
    things of the person that are nobody else's business."""
    carrier: dict[str, str] = {}
    with suppress(ImportError):
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        TraceContextTextMapPropagator().inject(carrier)
    return carrier


def _enter_trace(headers: Mapping[str, str]) -> Callable[[], None]:
    """Go on within the trace that headers name, unless one is running here already. Returns what leaves it."""
    with suppress(ImportError):
        from opentelemetry import context, trace
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        if not trace.get_current_span().get_span_context().is_valid:
            token = context.attach(TraceContextTextMapPropagator().extract(headers, context.get_current()))
            return lambda: context.detach(token)
    return lambda: None


@contextmanager
def in_trace_of(headers: Mapping[str, str]) -> Iterator[None]:
    """Within the trace that a caller names in its request."""
    leave = _enter_trace(headers)
    try:
        yield
    finally:
        leave()


def apart() -> Context:
    """A context for work that begins here and is no part of what goes on here: empty, but for the trace, to which that
    work can link."""
    found = Context()
    found.run(_enter_trace, trace_headers())
    return found


def bearer(key: SecretStr | str | None) -> dict[str, str]:
    """The header a key goes in; none without a key."""
    if not key:
        return {}
    return {"Authorization": f"Bearer {key.get_secret_value() if isinstance(key, SecretStr) else key}"}


def origin(url: str) -> tuple[str, str, int | None]:
    """The server an address is on, read as the client that connects reads it: what may be sent to one server is sent
    to no other."""
    parts = httpx.URL(url)
    return parts.scheme, parts.host, parts.port or PORTS.get(parts.scheme)


def root_errors(exc: BaseException) -> list[BaseException]:
    """What went wrong underneath: a group's own errors, one by one."""
    return [leaf for e in exc.exceptions for leaf in root_errors(e)] if isinstance(exc, BaseExceptionGroup) else [exc]


def status_of(exc: BaseException) -> int | None:
    """The status another server refused with, when one did."""
    return next((e.response.status_code for e in root_errors(exc) if isinstance(e, httpx.HTTPStatusError)), None)


def refused_with(exc: BaseException) -> str:
    """What went wrong in a word, without the address, which may hold a secret."""
    status = status_of(exc)
    return f"HTTP {status}" if status else type(root_errors(exc)[0]).__name__


def is_transient(exc: BaseException) -> bool:
    """Whether a failure may be over a moment later: no connection, a timeout, a gateway that is busy."""
    def one(e: BaseException) -> bool:
        if isinstance(e, httpx.HTTPStatusError):
            return e.response.status_code in RETRY_STATUSES
        # another HTTP library's errors go by the same names
        return isinstance(e, ConnectionError | TimeoutError) or any(
            c.__name__ in ("TransportError", "APIConnectionError") for c in type(e).__mro__)

    return all(map(one, root_errors(exc)))


def _blocked(address: str, allow: Iterable[str]) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if any(ip in ipaddress.ip_network(net, strict=False) for net in allow):
        return False
    # not is_global covers private, loopback, link-local and shared (100.64.0.0/10) ranges
    return not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified


def this_machine(host: str) -> bool:
    """Whether what is said to that host stays on this machine."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def public_address(url: str, *, allow_networks: Iterable[str] = (), schemes: Iterable[str] = ("http", "https")) -> str:
    """The address to connect to for `url`; refused when its scheme isn't allowed or its host resolves to any
    address that isn't on the public internet."""
    parsed = urlparse(url)
    if parsed.scheme not in set(schemes):
        raise PermissionDeniedError(f"URL scheme '{parsed.scheme}' is not allowed", fix="use http or https")
    host = parsed.hostname
    if not host:
        raise PermissionDeniedError(f"'{url}' has no host")
    allow = list(allow_networks)
    try:
        infos = socket.getaddrinfo(host, parsed.port or PORTS.get(parsed.scheme),
                                   type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise PermissionDeniedError(f"cannot resolve host '{host}'") from exc
    addresses = [str(info[4][0]) for info in infos]
    if not addresses or any(_blocked(address, allow) for address in addresses):
        raise PermissionDeniedError(
            f"'{host}' resolves to a private or local address", fix="add its network to allow_networks if trusted")
    return addresses[0]


class GuardedTransport(httpx.AsyncBaseTransport):
    """Checks every request's host (redirects included), then connects to the very address it checked, so a name
    that resolves differently a moment later (DNS rebinding) can't slip past. The Host header and the TLS name stay
    the site's own."""

    def __init__(self, inner: httpx.AsyncBaseTransport, allow_networks: Iterable[str] = ()) -> None:
        self.inner = inner
        self.allow = list(allow_networks)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        address = await asyncio.to_thread(public_address, str(request.url), allow_networks=self.allow)
        pinned = httpx.Request(request.method, request.url.copy_with(host=address), headers=request.headers,
                               stream=request.stream,
                               extensions={**request.extensions, "sni_hostname": request.url.host})
        return await self.inner.handle_async_request(pinned)

    async def aclose(self) -> None:
        await self.inner.aclose()


def client(*, timeout: float = 30.0, retries: int = 2, guard: bool = False, allow_networks: Iterable[str] = (),
           headers: dict[str, str] | None = None, base_url: str = "", transport: httpx.AsyncBaseTransport | None = None,
           follow: bool = True, **kwargs: Any) -> httpx.AsyncClient:
    """An async HTTP client. `guard=True` for URLs chosen by a model or found in outside content; `transport` to
    send somewhere other than the network (tests, an ASGI app); `follow=False` where a secret must not be led on to
    another address."""
    transport = transport or httpx.AsyncHTTPTransport(retries=retries)
    if guard:
        transport = GuardedTransport(transport, allow_networks)
    return httpx.AsyncClient(timeout=timeout, transport=transport, headers=headers, base_url=base_url,
                             follow_redirects=follow, **kwargs)


def pause(base: float, tried: int) -> float:
    """How long to wait before the next try: twice as long each time, and never the same for all who wait."""
    return base * 2.0 ** (tried - 1) * (0.5 + random.random())  # noqa: S311 - jitter, not security


async def request_with_retry(http: httpx.AsyncClient, method: str, url: str, *, attempts: int = 3,
                             backoff: float = 0.5, **kwargs: Any) -> httpx.Response:
    """Send a request, retrying timeouts, failed connections and 429/5xx gateway errors with exponential backoff and
    jitter. Only for reads and other calls that are safe to repeat: call `http.request` directly for sends that must
    happen at most once (writes, mail, approvals)."""
    for tried in range(1, attempts + 1):
        last = tried == attempts
        try:
            response = await http.request(method, url, **kwargs)
        except (httpx.TimeoutException, httpx.ConnectError):
            if last:
                raise
        else:
            if response.status_code not in RETRY_STATUSES or last:
                return response
        await asyncio.sleep(pause(backoff, tried))
    raise AssertionError("unreachable")


async def read_within(response: httpx.Response, most: int) -> bytes | None:
    """The body of a response that is streamed; None as soon as it is larger than `most` bytes."""
    data = bytearray()
    async for chunk in response.aiter_bytes():
        data += chunk
        if len(data) > most:
            return None
    return bytes(data)
