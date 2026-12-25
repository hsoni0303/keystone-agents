"""The MCP server: one FastMCP tool per catalogue operation, a middleware that lists only the caller's scopes (with
each schema cut to the caller's partition), and `serve` to run it as stateless HTTP."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from mcp.types import ToolAnnotations
from pydantic import Field

from keystone.mcp.server.arguments import input_schema
from keystone.mcp.server.calls import Calls, caller_from
from keystone.mcp.server.catalog import Catalog, Operation, build_catalog, load_openapi
from keystone.mcp.server.config import ServiceConfig, load_service
from keystone.mcp.server.upstream import Upstream


class OperationTool(Tool):
    """One upstream operation as an MCP tool. Its text is the view as JSON; its structured content is the view plus
    the trace. A refusal is an MCP error that still carries both, so the agent sees why."""

    operation: Operation = Field(exclude=True)
    calls: Any = Field(exclude=True)

    @classmethod
    def make(cls, op: Operation, calls: Calls) -> OperationTool:
        read_only = op.facts.risk == "read"
        return cls(name=op.name, description=op.description or op.key, parameters=input_schema(op, calls.config),
                   meta=op.facts.as_meta(), operation=op, calls=calls,
                   annotations=ToolAnnotations(title=op.name.replace("_", " "), readOnlyHint=True,
                                               destructiveHint=False, idempotentHint=read_only, openWorldHint=True))

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        calls: Calls = self.calls
        caller = caller_from(get_http_headers(include_all=True), calls.config)
        outcome = await calls.call(self.operation, arguments, caller)
        if outcome.refusal is not None:
            return ToolResult(content=outcome.refusal, structured_content=outcome.structured(), is_error=True)
        return ToolResult(content=json.dumps(outcome.view, ensure_ascii=False, default=str),
                          structured_content=outcome.structured())


class ScopeFilter(Middleware):
    """Lists only the tools in the caller's scopes, each with the arguments its partition offers."""

    def __init__(self, calls: Calls) -> None:
        self.calls = calls

    async def on_list_tools(self, context: MiddlewareContext[Any], call_next: Any) -> Any:
        tools = await call_next(context)
        caller = caller_from(get_http_headers(include_all=True), self.calls.config)
        shown = []
        for tool in tools:
            op = self.calls.catalog.tool(tool.name)
            if op is None:
                shown.append(tool)
            elif self.calls.visible(op, caller):
                shown.append(tool.model_copy(update={"parameters": input_schema(op, self.calls.config,
                                                                                caller.partition)}))
        return shown


def instructions(catalog: Catalog) -> str:
    lines = [f"Read-only tools over the {catalog.service} API. Every list says how many rows came back and whether "
             "it was cut; ask again with `limit` or `fields` rather than guessing."]
    lines += [f"Not offered: {key}. {why}" for key, why in catalog.unavailable().items()]
    return "\n".join(lines)


def build_server(config: ServiceConfig, catalog: Catalog | None = None, *,
                 transport: httpx.AsyncBaseTransport | None = None) -> FastMCP:
    """The MCP server for a service. `transport` sends upstream calls somewhere other than the network (tests)."""
    catalog = catalog or build_catalog(config, load_openapi(config.openapi_source()))
    calls = Calls(config, catalog, Upstream(config, catalog, transport=transport))
    server: FastMCP = FastMCP(name=config.service, instructions=instructions(catalog), middleware=[ScopeFilter(calls)])
    for op in catalog.tools():
        server.add_tool(OperationTool.make(op, calls))
    return server


def serve(path: str | Path, *, host: str = "127.0.0.1", port: int = 8765, base_url: str | None = None) -> None:
    """Run a service folder (its `tools.yaml`) as stateless streamable HTTP at `/mcp`."""
    config = load_service(path)
    if base_url:
        config = config.model_copy(update={"base_url": base_url})
    build_server(config).run(transport="http", host=host, port=port, stateless_http=True, show_banner=False)
