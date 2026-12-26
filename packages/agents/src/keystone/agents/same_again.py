"""An agent that reads the same thing a third time, after it came back the same twice, is told to use what it holds. A
different result in between starts the count anew, and so does anything that was changed meanwhile."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool

from keystone.context.stubs import result_ids
from keystone.core.middleware import ToolHandler, ToolOutcome, not_run
from keystone.core.references import bare
from keystone.core.run import RunContext, current
from keystone.core.state import REMINDER_NAME
from keystone.core.tooling import meta_of, writes

ENOUGH = 2
"""Equal answers to equal calls, after which the next one isn't made."""
READ_BACK = "read_back"
PIECE = {"search", "rows"}
SEARCHES = 10
"""Pieces of one text read for one question, by a search or by lines, after which no more are."""
SEARCHED = ("You have read {times} pieces of this text. It was not searched again: answer with what you found, and say "
            "what you could not find.")
MARK = "same_again"
"""In the artifact of an answer that says a call was not made."""
TOLD = ("This very call was made {times} times already and brought the same each time{held}. It was not made again: "
        "use what you hold, ask for something else, or say what is missing.")


ROUNDS = 3
"""Calls of one question that weren't made for this, after which the agent is told to finish and offered no more."""


def refused_again(messages: Sequence[Any]) -> int:
    """How many calls since the newest question were not made because they would have brought nothing new."""
    start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage) and m.name != REMINDER_NAME),
                default=0)
    return sum(isinstance(m, ToolMessage) and isinstance(m.artifact, dict) and MARK in m.artifact
               for m in messages[start:])


def _same(call: Any) -> str:
    return json.dumps([call["name"], call.get("args") or {}], sort_keys=True, default=str)


class SameAgain(AgentMiddleware[Any, Any, Any]):
    """Only for tools that read. Keystone's own are left out: they wait for others, or look at what changes."""

    def __init__(self, tools: Sequence[BaseTool]) -> None:
        super().__init__()
        self.changing = {t.name for t in tools if writes(t)}

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        tool = request.tool
        if request.tool_call["name"] == READ_BACK and (request.tool_call.get("args") or {}).keys() & PIECE:
            return self._searched_enough(request) or await handler(request)
        if tool is None or writes(tool) or meta_of(tool).kind == "keystone" or meta_of(tool).polled:
            return await handler(request)
        ctx = current(request.runtime)
        before = list(self._before(request))
        if len(before) < ENOUGH or len({self._brought(m, ctx) for m in before[-ENOUGH:]}) > 1:
            return await handler(request)
        ctx.emit("tool.same_again", tool=tool.name, times=len(before))
        ids = result_ids(before[-1])
        told = not_run(request, TOLD.format(times=len(before), held=f" ({', '.join(ids)})" if ids else ""))
        return told.model_copy(update={"artifact": {MARK: True}})

    @staticmethod
    def _searched_enough(request: ToolCallRequest) -> ToolMessage | None:
        """Told in place of one more search of a text that was searched so often for this question, each time for other
        words. A page that was opened again is the same text."""
        ctx = current(request.runtime)

        def text(call: Any) -> str:
            args = call.get("args") or {}
            if not args.keys() & PIECE:
                return ""
            held = ctx.results.get(bare(str(args.get("id"))))
            url = held.value.get("url") if held is not None and isinstance(held.value, dict) else None
            return str(url or args.get("id")).partition("#")[0]

        messages = request.state["messages"]
        start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
        now = text(request.tool_call)
        times = sum(call["name"] == READ_BACK and call["id"] != request.tool_call["id"] and text(call) == now
                    for m in messages[start:] if isinstance(m, AIMessage) for call in m.tool_calls)
        if times < SEARCHES:
            return None
        ctx.emit("tool.same_again", tool=READ_BACK, times=times)
        return not_run(request, SEARCHED.format(times=times)).model_copy(update={"artifact": {MARK: True}})

    def _before(self, request: ToolCallRequest) -> Iterator[ToolMessage]:
        """What equal calls of this question brought, since anything was last changed."""
        messages = request.state["messages"]
        start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
        wanted, equal, found = _same(request.tool_call), set[str | None](), list[ToolMessage]()
        for message in messages[start:]:
            if isinstance(message, AIMessage):
                equal |= {c["id"] for c in message.tool_calls if _same(c) == wanted}
            elif isinstance(message, ToolMessage) and message.name in self.changing:
                found.clear()
            elif isinstance(message, ToolMessage) and message.tool_call_id in equal and not (
                    isinstance(message.artifact, dict) and MARK in message.artifact):
                found.append(message)
        yield from found

    @staticmethod
    def _brought(message: ToolMessage, ctx: RunContext) -> str:
        """What it read, without the name each result has of its own."""
        held = [r.value for id in result_ids(message) if (r := ctx.results.get(id)) is not None]
        return json.dumps(held, sort_keys=True, default=str) if held else str(message.content)
