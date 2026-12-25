"""What every response and request gets, whatever the route: security headers, and a cap on a request's size."""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from keystone.server.errors import Refused

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
    "Cache-Control": "no-store",
}
"""The server answers with data, never with a page to show: nothing in an answer may run, load or be framed. A
frontend sets its own headers where it is served from."""
HTTPS_ONLY = "max-age=31536000; includeSubDomains"
API_PAGES = ("/docs", "/redoc")


class Guard:
    """ASGI middleware. A route's own headers win over `HEADERS`. One that says itself who may frame it
    (`frame-ancestors`) goes without the older header, which knows only nobody or this host."""

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        taken = 0

        async def counted() -> Message:
            nonlocal taken
            message = await receive()
            taken += len(message.get("body", b""))
            if taken > self.max_bytes:
                raise Refused(413, "request.too_large", f"a request may have {self.max_bytes:,} bytes")
            return message

        async def guarded(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                says_who = "frame-ancestors" in headers.get("Content-Security-Policy", "")
                left_out = {"X-Frame-Options"} if says_who else set[str]()
                if scope["path"].startswith(API_PAGES):
                    left_out.add("Content-Security-Policy")
                for name, value in HEADERS.items():
                    if name not in left_out:
                        headers.setdefault(name, value)
                if scope["scheme"] == "https":
                    headers.setdefault("Strict-Transport-Security", HTTPS_ONLY)
                if headers.get("content-type", "").startswith("text/event-stream"):
                    headers.setdefault("X-Accel-Buffering", "no")  # nginx would hold the events back
            await send(message)

        await self.app(scope, counted, guarded)
