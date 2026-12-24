"""What keystone's middlewares share: the shape of a tool call's handler, the answer to a call that isn't run, and the
base of those that change what each model call is sent and nothing else."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

StateT = TypeVar("StateT", bound=AgentState[Any])
ToolOutcome = ToolMessage | Command[Any]
ToolHandler = Callable[[ToolCallRequest], Awaitable[ToolOutcome]]


def offered(tool: Any) -> str:
    """The name of a tool as a model request has it: a tool, or what a provider brings itself."""
    return str(tool.get("name") or "") if isinstance(tool, dict) else str(tool.name)


def not_run(request: ToolCallRequest, why: str) -> ToolMessage:
    """What the model is answered for a call that was stopped or never made."""
    return ToolMessage(why, tool_call_id=request.tool_call["id"] or "", name=request.tool_call["name"], status="error")


class RequestMiddleware(AgentMiddleware[StateT, Any, Any]):
    def prepared(self, request: ModelRequest) -> ModelRequest:
        """The request as it is sent."""
        raise NotImplementedError

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> Any:
        return handler(self.prepared(request))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        return await handler(self.prepared(request))
