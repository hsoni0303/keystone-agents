"""Around every tool call: an argument the tool doesn't take is sent back instead of being dropped without a word, a
read that fails for a moment is tried again, and a tool that breaks becomes something the agent is told, never the end
of the person's question."""

from __future__ import annotations

import asyncio
import logging

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.tools import BaseTool, ToolException
from langgraph.errors import GraphBubbleUp
from pydantic import BaseModel

from keystone.core.errors import described
from keystone.core.fencing import fence
from keystone.core.http import is_transient, pause, root_errors
from keystone.core.middleware import ToolHandler, ToolOutcome, not_run
from keystone.core.run import current
from keystone.core.tooling import meta_of, parameters_of, writes

log = logging.getLogger("keystone.tools")

MOST_SAID = 400
"""Characters of an error that an agent is told."""


def known_arguments(tool: BaseTool) -> set[str] | None:
    """The argument names the model is shown; None when the tool takes any."""
    declared = tool.args_schema
    if isinstance(declared, type) and issubclass(declared, BaseModel) and declared.model_config.get("extra") == "allow":
        return None
    schema = parameters_of(tool)
    return None if schema.get("additionalProperties") else set(schema.get("properties") or {})


def _unknown(request: ToolCallRequest, tool: BaseTool) -> str | None:
    known = None if meta_of(tool).checks_arguments else known_arguments(tool)
    extra = [] if known is None else sorted(set(request.tool_call.get("args") or {}) - known)
    if not extra:
        return None
    takes = ", ".join(sorted(known or ())) or "none"
    return (f"{tool.name} takes no argument named {', '.join(extra)}; it takes: {takes}. Nothing ran: call it again "
            "with its own arguments.")


class ToolGuard(AgentMiddleware):
    def __init__(self, *, attempts: int = 3, backoff: float = 0.5) -> None:
        super().__init__()
        self.attempts = attempts
        self.backoff = backoff

    def _again(self, tool: BaseTool, exc: Exception, attempt: int) -> bool:
        """Only a read is repeated, and only for a failure that may be over a moment later. A member of the team is no
        read: its own tools are guarded."""
        meta = meta_of(tool)
        return (attempt < self.attempts and meta.kind != "keystone" and meta.risk == "read" and not writes(tool)
                and is_transient(exc))

    @staticmethod
    def _failed(request: ToolCallRequest, tool: BaseTool, exc: Exception) -> str:
        meant = isinstance(exc, ToolException)  # the tool says what is wrong; it did not break
        said = (str(exc) if meant else "; ".join(map(described, root_errors(exc))))[:MOST_SAID]
        if meant:
            log.info("tool %s refused a call", tool.name)  # its words may hold what it found
        else:
            log.warning("tool %s failed", tool.name, exc_info=exc)
        current(request.runtime).emit("tool.failed", tool=tool.name, error=said)
        if meta_of(tool).outside:
            said = fence(said, tool.name, "error")
        if writes(tool):
            return (f"{tool.name} broke off ({said}). It may or may not have taken effect: check that before anything "
                    "else, and don't send it again unasked.")
        if meant:
            return f"{tool.name} says: {said}. Call it again if you can put that right, else say what is missing."
        why = "can't be reached now" if is_transient(exc) else "failed"
        return f"{tool.name} {why} ({said}). Go on without it if you can, and say what is missing because of it."

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        tool = request.tool
        if tool is None:
            return await handler(request)
        current(request.runtime).emit("tool.called", tool=tool.name, id=request.tool_call["id"])
        text = _unknown(request, tool)
        attempt = 0
        while text is None:
            attempt += 1
            try:
                return await handler(request)
            except GraphBubbleUp:  # a question to the person, not a failure
                raise
            except Exception as exc:
                if self._again(tool, exc, attempt):
                    await asyncio.sleep(pause(self.backoff, attempt))
                    continue
                text = self._failed(request, tool, exc)
        return not_run(request, text)
