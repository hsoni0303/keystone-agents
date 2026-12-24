"""`ResultCapture` holds what any data tool returns, keystone's or not (G1); keystone's own data tools hold their
results themselves (`keystone.core.holding`) and return the view with the ids in `artifact`."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from keystone.core.holding import captured
from keystone.core.run import current


class ResultCapture(AgentMiddleware):
    """Holds what data tools return and gives the model the view; text is fenced as data (G13)."""

    @staticmethod
    def _capture(request: ToolCallRequest, message: ToolMessage) -> ToolMessage:
        if request.tool is None:
            return message
        return captured(current(request.runtime), request.tool, dict(request.tool_call.get("args") or {}), message)

    async def awrap_tool_call(self, request: ToolCallRequest,
                              handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]]
                              ) -> ToolMessage | Command[Any]:
        outcome = await handler(request)
        return self._capture(request, outcome) if isinstance(outcome, ToolMessage) else outcome

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]]
                       ) -> ToolMessage | Command[Any]:
        outcome = handler(request)
        return self._capture(request, outcome) if isinstance(outcome, ToolMessage) else outcome
