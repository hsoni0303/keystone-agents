"""The upstream API, read only: an httpx hook refuses every request but GET and the exact POSTs the catalogue allows
(declared simulations), a second wall behind the risk levels (G12). Reads are retried; nothing else is sent."""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote

import httpx

from keystone.core import http
from keystone.core.errors import PermissionDeniedError
from keystone.mcp.server.catalog import Catalog, Operation
from keystone.mcp.server.config import ServiceConfig
from keystone.mcp.server.views import trace


def path_pattern(template: str) -> re.Pattern[str]:
    """`/grades/{id}/preview` as a regex matching any one segment for each parameter."""
    return re.compile(re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(template)))


class Upstream:
    def __init__(self, config: ServiceConfig, catalog: Catalog,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self.posts = [path_pattern(op.path) for op in catalog.tools() if op.method == "POST"]
        self.http = http.client(timeout=config.timeout, base_url=config.base_url, transport=transport,
                                event_hooks={"request": [self._guard]})

    async def _guard(self, request: httpx.Request) -> None:
        if request.method == "GET":
            return
        if request.method == "POST" and any(p.fullmatch(request.url.path) for p in self.posts):
            return
        raise PermissionDeniedError(f"{request.method} {request.url.path} is not a read this server may send")

    async def read(self, op: Operation, args: dict[str, Any], headers: dict[str, str]
                   ) -> tuple[int, Any, dict[str, Any]]:
        """Send one read: (status, body as JSON or text, trace)."""
        path = op.path
        query: dict[str, Any] = {}
        body: dict[str, Any] = {}
        for p in op.params:
            if p.name not in args:
                continue
            if p.where == "path":
                path = path.replace("{" + p.name + "}", quote(str(args[p.name]), safe=""))
            elif p.where == "query":
                query[p.name] = args[p.name]
            else:
                body[p.name] = args[p.name]
        started = time.perf_counter()
        response = await http.request_with_retry(self.http, op.method, path, params=query, json=body or None,
                                                 headers=headers, attempts=self.config.retries)
        try:
            found: Any = response.json()
        except ValueError:
            found = response.text
        took = (time.perf_counter() - started) * 1000
        return response.status_code, found, trace(op.method, path, response.status_code, len(response.content), took)

    async def aclose(self) -> None:
        await self.http.aclose()
