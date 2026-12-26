"""Answer now: the person doesn't want to wait for the rest. The tool call the top agent is waiting on is stopped (a
member's whole run, a plan with all its steps, a slow page), and the agent answers with what the run holds.

- A write in progress is always finished first, and no new one starts.
- What a stopped member had already read stays held and can be cited.
- The model's own reply in progress is not cut off once it says something: it may already be the answer. One that is
  still only thinking is given up, and asked for again with little thinking."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.runnables.config import ensure_config, merge_configs, set_config_context

from keystone.agents.plans import stop_plans
from keystone.core.middleware import ToolHandler, ToolOutcome, not_run
from keystone.core.run import RunContext, current
from keystone.core.state import EDITING, REMINDER_NAME, SUBMITTING
from keystone.core.tooling import writes

ALLOWED = frozenset({*SUBMITTING, *EDITING, "read_back", "calculate", "query", "lookup"})
"""Tools still run once the answer is wanted: finishing, and working with what is held."""

STOPPED = "Stopped: the person wants the answer now."
NOTE = ("The person wants the answer now: the work was stopped. Finish at once with what you hold. Keep it short: the "
        "main finding with its figures in a few sentences, and one line on each thing you could not cover. No "
        "sections, tables or advice.{held} No tool brings in anything new from here on.")
SHOWN_RESULTS = 40
"""Held results that the agent is told of by name, the newest."""
POLL = 0.05
"""How often work looks whether it is to be stopped, in seconds: a person waits for this."""


def ask_answer_now(ctx: RunContext) -> None:
    if not ctx.stop.asked:
        ctx.stop.asked = True
        ctx.emit("answer_now.asked")


def held(ctx: RunContext) -> str:
    """What the run holds, stopped members' results included: the agent may not have seen those."""
    ids = ctx.results.ids()
    if not ids:
        return ""
    named = [f"{rid} ({r.source or r.kind})" for rid in ids[-SHOWN_RESULTS:] if (r := ctx.results.get(rid))]
    return f" Held: {', '.join(named)}; read_back shows one you haven't seen."


class _Listening(AsyncCallbackHandler):
    """Whether a reply under way says something yet, beyond its thinking."""

    says = False

    async def on_llm_new_token(self, token: str | list[str | dict[str, Any]], *, chunk: Any = None, **_: Any) -> None:
        said = token.strip() if isinstance(token, str) else token
        self.says |= bool(said or getattr(getattr(chunk, "message", None), "tool_call_chunks", None))


class AnswerNow(AgentMiddleware):
    def __init__(self, quick: Callable[[], BaseChatModel] | None = None) -> None:
        """`quick`: the agent's model with little thinking."""
        super().__init__()
        self.quick = quick

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        self._told(current(runtime), done=False)
        return None

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        if not ctx.stop.asked or ctx.frame.depth or ctx.service("_told_answer_now"):
            return None
        self._told(ctx, done=True)
        return {"messages": [HumanMessage(NOTE.format(held=held(ctx)), name=REMINDER_NAME)]}

    def after_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        if ctx.frame.depth == 0:
            ctx.stop.asked = False
        return None

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        ctx = current(request.runtime)
        if ctx.frame.depth:
            return await handler(request)
        quick = self.quick() if self.quick is not None else request.model
        if ctx.stop.asked:
            return await handler(request.override(model=quick))
        heard = _Listening()
        with set_config_context(merge_configs(ensure_config(), {"callbacks": [heard]})) as context:
            work = asyncio.get_running_loop().create_task(_made(handler, request), context=context)
            if not await _stopped(work, ctx, lambda: not heard.says):
                return work.result()
        note = HumanMessage(NOTE.format(held=held(ctx)), name=REMINDER_NAME)
        return await handler(request.override(messages=[*request.messages, note], model=quick))

    @staticmethod
    def _told(ctx: RunContext, *, done: bool) -> None:
        if ctx.frame.depth == 0:
            ctx.services["_told_answer_now"] = done

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        ctx = current(request.runtime)
        name = request.tool_call["name"]
        if name in ALLOWED:
            return await handler(request)
        if ctx.stop.asked:
            return not_run(request, STOPPED)
        if request.tool is not None and writes(request.tool):
            with ctx.stop.writing():
                return await handler(request)
        if ctx.frame.depth:
            return await handler(request)  # stopped with its caller's call
        return await self._until_asked(request, handler, ctx)

    async def _until_asked(self, request: ToolCallRequest, handler: ToolHandler, ctx: RunContext) -> ToolOutcome:
        work = asyncio.ensure_future(handler(request))
        if await _stopped(work, ctx, lambda: not ctx.stop.busy_writing):
            return not_run(request, STOPPED)
        return work.result()


async def _made(handler: Callable[[ModelRequest], Awaitable[ModelResponse]], request: ModelRequest) -> ModelResponse:
    return await handler(request)


async def _stopped(work: asyncio.Future[Any], ctx: RunContext, may_stop: Callable[[], bool]) -> bool:
    """Wait for `work`, or give it up when the person wants the answer now and it may be stopped."""
    try:
        while not work.done():
            await asyncio.wait({work}, timeout=POLL)
            if ctx.stop.asked and may_stop() and not work.done():
                stop_plans(ctx)
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await work
                return True
    finally:
        work.cancel()
    return False
