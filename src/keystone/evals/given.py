"""What a case gives instead of the world: a tool's result, or the pages of the web. The agent can't tell, and what it
is given is held, fenced and checked as the real thing would be."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from keystone.core.holding import captured
from keystone.core.run import current
from keystone.core.tooling import with_meta
from keystone.core.views import text_of
from keystone.evals.recording import recorder
from keystone.tools import PageReader
from keystone.tools.config import FetchConfig
from keystone.tools.pages import Page, PageError, page_tables, page_text

GIVEN = "eval_results"
"""The service that holds the results a case gives, by the tool's name."""


class GivenResults(AgentMiddleware):
    """Answers a call to a tool with what the case gives for it. It stands where the tool would have run: the call is
    approved, held and shown like any other."""

    async def awrap_tool_call(self, request: ToolCallRequest,
                              handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]]
                              ) -> ToolMessage | Command[Any]:
        ctx, call = current(request.runtime), request.tool_call
        given: Mapping[str, Any] = ctx.service(GIVEN) or {}
        if call["name"] not in given or request.tool is None:
            return await handler(request)
        said = text_of(given[call["name"]])
        if (seen := recorder()) is not None and call["id"] is not None:
            seen.gave(call["id"], call["name"], dict(call["args"]), said)
        message = ToolMessage(said, tool_call_id=call["id"], name=call["name"])
        # a tool that holds its own results isn't there to do it
        return captured(ctx, with_meta(request.tool.model_copy(), holds=False), dict(call["args"]), message)


class GivenPages(PageReader):
    """The web as the case gives it: no other page is there, and nothing goes out."""

    def __init__(self, pages: Mapping[str, str], config: FetchConfig | None = None) -> None:
        super().__init__(config)
        self.pages = {url.rstrip("/"): html for url, html in pages.items()}

    async def read(self, url: str, *, tables: bool = False) -> Page:
        html = self.pages.get(url.rstrip("/"))
        if html is None:
            raise PageError(f"{url} answered 404")
        return await asyncio.to_thread(page_tables if tables else page_text, html.encode(), url, "utf-8")
