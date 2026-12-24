"""The server as those who run it see it: every request told to the project's watchers, and `GET /metrics`."""

from __future__ import annotations

import hmac
import time
from collections.abc import MutableMapping
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request, Response
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from keystone.core.http import in_trace_of
from keystone.observability import Observability, Requested, observe
from keystone.observability.chores import Chore
from keystone.server.errors import Refused

if TYPE_CHECKING:
    from keystone.agents import Keystone

UNKNOWN = "unknown"
"""The route of a request that no route took: its path is somebody's own words."""


class Told:
    """ASGI middleware that tells the watchers of each request once it is answered. A run links to the trace that its
    caller names (`traceparent`); it has one of its own all the same, for its id follows from the run's."""

    def __init__(self, app: ASGIApp, *, observed: Observability) -> None:
        self.app = app
        self.observed = observed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        began, status = time.perf_counter(), 500

        async def noted(message: MutableMapping[str, Any]) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            with in_trace_of(Headers(scope=scope)):
                await self.app(scope, receive, noted)
        finally:
            route = getattr(scope.get("route"), "path", UNKNOWN)
            self.observed.watch.pass_on("requested", Requested(scope["method"], route, status,
                                                            time.perf_counter() - began))


def observed_app(app: FastAPI, keystone: Keystone) -> list[Chore]:
    """Watch the server too, when the project has `observability:`, and what it is to do beside answering. Call it once
    the other middleware is on: what is added last sees a request first."""
    observed = observe(keystone)
    if observed is None:
        return []
    app.add_middleware(Told, observed=observed)
    if (metrics := observed.metrics) is not None:
        token = metrics.config.token

        @app.get("/metrics", include_in_schema=False)
        async def scraped(request: Request) -> Response:
            said = request.headers.get("authorization", "")
            if token is not None and not hmac.compare_digest(
                    said.encode(), f"Bearer {token.get_secret_value()}".encode()):
                raise Refused(401, "auth.required", "the metrics ask for their own token",
                              fix="send it as `Authorization: Bearer ...`", headers={"WWW-Authenticate": "Bearer"})
            page, kind = metrics.page(request.headers.get("accept", ""))
            return Response(page, headers={"content-type": kind})
    return observed.chores()
