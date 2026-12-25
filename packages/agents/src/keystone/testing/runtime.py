"""Calling a keystone tool directly in a test, with a run context and no agent around it."""

from __future__ import annotations

import uuid
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from keystone.core.run import RunContext


def tool_runtime(ctx: RunContext, state: dict[str, Any] | None = None, call_id: str | None = None
                 ) -> ToolRuntime[Any, Any]:
    return ToolRuntime(state=state or {"messages": []}, context=ctx, config={}, stream_writer=lambda _: None,
                       tool_call_id=call_id or f"call_{uuid.uuid4().hex[:8]}", store=None)


async def invoke_tool(tool: BaseTool, ctx: RunContext, state: dict[str, Any] | None = None, /,
                      **args: Any) -> ToolMessage:
    """Run `tool` as an agent would, with `ctx` as the run context; returns its ToolMessage."""
    runtime = tool_runtime(ctx, state)
    call = {"name": tool.name, "args": {**args, "runtime": runtime}, "id": runtime.tool_call_id,
            "type": "tool_call"}
    message = await tool.ainvoke(call)
    if not isinstance(message, ToolMessage):
        raise TypeError(f"{tool.name} returned {type(message).__name__}, not a ToolMessage")
    return message
