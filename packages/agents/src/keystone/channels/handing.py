"""An agent hands the person's question on, as it stands, to another that answers it in the same chat: a quick one to a
thorough one. The chat then has one question and one answer. Only the agent a person asked does so, and once."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command
from pydantic import Field

from keystone.channels.rules import ChannelError
from keystone.core.errors import KeystoneError
from keystone.core.middleware import ToolHandler, ToolOutcome, not_run
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec
from keystone.core.state import ASKED_BY_AGENT, FINAL, REMOVED, SPOKEN, question_at
from keystone.core.tooling import Runtime, own_tool, takes_long

if TYPE_CHECKING:
    from keystone.channels.book import Channels

HAND_ON_TO = "hand_on_to"
"""The service with the agent the person chose for a question, whoever they asked it (`forwardedProps.hand_on_to`)."""
HANDED_ON = "handed_on"
"""The service that says that this question was handed on already."""
MUCH = "Not done: this takes minutes, and is made by one of: {}. Call hand_on now."


class HandsOn(AgentMiddleware[Any, Any, Any]):
    def __init__(self, channels: Channels, spec: AgentSpec, agents: Mapping[str, AgentSpec]) -> None:
        super().__init__()
        self.channels, self.to = channels, spec.hands_on_to
        self.tools = [own_tool(self._tool(), description="\n".join([
            "Give the person's question, as it stands, to another agent, who answers it here in your place. Judge by "
            "what the question takes, before you do anything else: what you have read is lost. You write nothing "
            "then. To one of:",
            *(f"- {name}: {' '.join(agents[name].description.split())}" for name in self.to if name in agents)]))]

    def _tool(self) -> Any:
        async def hand_on(to: Annotated[str, Field(description="the name of the agent")], runtime: Runtime
                          ) -> Command[Any] | str:
            ctx = current(runtime)
            try:
                ended = await self._handed(ctx, to, runtime.state["messages"])
            except KeystoneError as exc:
                return f"Not handed on: {exc.advice}"
            return Command(update=ended | {"messages": [
                ToolMessage(f"{to} answers it.", tool_call_id=runtime.tool_call_id or "")]})

        return hand_on

    async def _handed(self, ctx: RunContext, to: str, messages: list[Any]) -> dict[str, Any]:
        if (why := _why_not(ctx)) is not None:
            raise ChannelError(why, fix="answer it yourself")
        threads = self.channels.at_work()
        if to not in self.to or not threads.may(ctx.principal, to):
            raise ChannelError(f"'{to}' takes no questions from you", fix=f"use one of: {', '.join(self.to)}")
        if to in (ctx.service(REMOVED) or ()):
            raise ChannelError(f"the person removed '{to}' from their team", fix="answer it yourself")
        id = uuid.uuid5(uuid.NAMESPACE_OID, f"{ctx.run_id} {HANDED_ON}").hex[:12]  # once, also after a crash
        run_id = await threads.hand_on(ctx, to, messages[question_at(messages)], id=id)
        ctx.emit("work.handed_on", agent=to, run_id=run_id)
        return {FINAL: {"kind": HANDED_ON, "object": {"to": to}, "text": "", "flags": [], "call_id": None}}

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """What the person chose holds before a model is asked."""
        ctx, messages = current(runtime), state["messages"]
        to = ctx.service(HAND_ON_TO)
        if to is None or _why_not(ctx) or any(isinstance(m, AIMessage) for m in messages[question_at(messages):]):
            return None
        return await self._handed(ctx, to, messages) | {"jump_to": "end"}

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        ctx, tool = current(request.runtime), request.tool
        if tool is not None and takes_long(tool, request.tool_call.get("args") or {}) and _why_not(ctx) is None:
            return not_run(request, MUCH.format(", ".join(self.to)))
        return await handler(request)


def _why_not(ctx: RunContext) -> str | None:
    if ctx.frame.depth or ctx.alone or ctx.service(ASKED_BY_AGENT):
        return "only the agent a person asked hands a question on"
    if ctx.service(HANDED_ON):
        return "this question was handed on to you"
    return "the person waits for you to speak" if ctx.service(SPOKEN) else None
