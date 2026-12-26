"""Longer work that a person asks for in the lasting chat with their assistant goes to a chat of its own, by code: told
to do so in words, a model did it in the chat all the same, for minutes, or in both places. In a chat begun for a
question the work is done there."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage

from keystone.channels.rules import in_lasting_chat
from keystone.core.depth import DEPTH, RESEARCH
from keystone.core.holding import was_refused
from keystone.core.middleware import ToolHandler, ToolOutcome, not_run
from keystone.core.run import UNATTENDED, RunContext, current
from keystone.core.said import longer_work
from keystone.core.state import EDITING, SUBMITTING, question_at
from keystone.core.tooling import meta_of, takes_long
from keystone.tools import (
    CHANNEL_TOOLS,
    FILE_TOOLS,
    OPEN_THREAD,
    OWN_AGENT_TOOLS,
    SKILL_TOOLS,
    STANDING_TOOLS,
    TODO_TOOLS,
)
from keystone.tools.screen import OPEN_SCREEN

SEND_ON = "Not done: this is longer work and has a chat of its own. Call open_thread now."
TOO_LONG = "Not done: this takes minutes and is never made in this chat. Call open_thread for it."
ELSEWHERE = ("Not done: the chat you opened does this work. Say that it is under way; only what the person asked "
             "besides it is done here.")
HERE = CHANNEL_TOOLS | STANDING_TOOLS | OWN_AGENT_TOOLS | TODO_TOOLS | SKILL_TOOLS | FILE_TOOLS | {
    *SUBMITTING, *EDITING, "ask_user", OPEN_SCREEN}
"""What is used in the chat at any time: the answer itself, and a file the person attached, seen in no other chat."""


class SendsOn(AgentMiddleware[Any, Any, Any]):
    """Each of the two rounds is held back once, so that nobody ends without an answer."""

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        ctx, tool = current(request.runtime), request.tool
        if tool is None or tool.name in HERE or meta_of(tool).lasting or not _may_open(ctx):
            return await handler(request)
        why = TOO_LONG if takes_long(tool, request.tool_call.get("args") or {}) else _held_back(request, ctx)
        if why is None:
            return await handler(request)
        ctx.emit("work.sent_on", tool=tool.name)
        return not_run(request, why)


def _may_open(ctx: RunContext) -> bool:
    return ctx.frame.depth == 0 and ctx.service(UNATTENDED) is None and in_lasting_chat(ctx)


def _held_back(request: ToolCallRequest, ctx: RunContext) -> str | None:
    """Why a call has to wait, if it does."""
    answers = list(_answers(request.state["messages"]))
    said = {str(m.content) for m in answers}
    if any(m.name == OPEN_THREAD and not was_refused(m) for m in answers):
        return ELSEWHERE if ELSEWHERE not in said else None
    asks = longer_work(str(ctx.service("question") or ""), ctx.pack.words if ctx.pack else None)
    asks = asks or ctx.service(DEPTH) == RESEARCH
    return SEND_ON if asks and SEND_ON not in said and not any(_ran(m) for m in answers) else None


def _answers(messages: list[Any]) -> Iterator[ToolMessage]:
    yield from (m for m in messages[question_at(messages) + 1:] if isinstance(m, ToolMessage))


def _ran(message: ToolMessage) -> bool:
    return message.name not in HERE and str(message.content) != TOO_LONG
