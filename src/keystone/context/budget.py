"""`ContextBudget`: before each model call, count the prompt; past its room in the window, clear old reasoning and then
the oldest tool results to stubs, down to the low-water mark. Every clearing event is kept in state and re-applied
identically on later calls, so the prompt only grows at its end and the server's prefix cache holds.

Clearing is rare on purpose: each event changes the prompt early on and costs the server a read of all that follows, so
one event makes room for many calls. The low-water mark therefore never lies under what an event can't clear (the
instructions, the tools, the question) plus a share of the room above it: with less, every call is an event and every
result is cleared before it is used.

A model that finds its window full all the same (it is smaller than thought, or its server counts otherwise) is asked
once more after an event that takes the same share off what was sent."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain.agents.middleware.types import ExtendedModelResponse
from langchain_core.exceptions import ContextOverflowError
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.types import Command

from keystone.context.config import BudgetSettings
from keystone.context.counting import ApproxCounter, PrefilteredCounter, PromptCounter, prompt_chars
from keystone.context.stubs import make_stub, result_ids
from keystone.core.display import DEFAULT_DISPLAY
from keystone.core.run import RunContext, current
from keystone.core.state import CLEARINGS, question_at, read
from keystone.core.tokens import CHARS_PER_TOKEN, DEFAULT_CONTEXT_TOKENS, has_reasoning, without_reasoning

log = logging.getLogger("keystone.context")
STUB_SHARE = 0.02
"""The most of the prompt's room one stub's text or figures take: stubs stay for good, and many must fit a small one."""
Clearing = dict[str, Any]
Reminder = Callable[[RunContext, list[str]], str | None]
"""(run context, the ids of the results just cleared) -> what the agent should still know, or None."""


class BudgetState(AgentState[Any]):
    keystone_clearings: NotRequired[list[Clearing]]


def apply_clearings(messages: Sequence[AnyMessage], clearings: Sequence[Clearing]) -> list[AnyMessage]:
    """The messages with every recorded clearing applied, in order (later events win)."""
    stubs: dict[str, str] = {}
    reasoning: set[str] = set()
    inputs: dict[str, dict[str, Any]] = {}
    reminder: dict[str, str] = {}
    for event in clearings:
        stubs.update(event.get("stubs", {}))
        reasoning.update(event.get("reasoning", []))
        for mid, calls in event.get("inputs", {}).items():
            inputs.setdefault(mid, {}).update(calls)
        reminder = event.get("reminder") or reminder  # the latest says how things stand
    out: list[AnyMessage] = []
    for original in messages:
        message, mid = original, original.id or ""
        if isinstance(message, ToolMessage):
            content = stubs.get(mid, message.content)
            if mid in reminder:
                content = f"{content}\n\n{reminder[mid]}"
            if content is not message.content:
                message = message.model_copy(update={"content": content})
        elif isinstance(message, AIMessage):
            if mid in reasoning:
                message = without_reasoning(message)
            if mid in inputs:
                calls = [{**c, "args": inputs[mid].get(c.get("id") or "", c["args"])} for c in message.tool_calls]
                message = message.model_copy(update={"tool_calls": calls})
        out.append(message)
    return out


def marks(window: int, settings: BudgetSettings, fixed: int = 0) -> tuple[int, int]:
    """The tokens a prompt may take in this window, and what a clearing event brings it down to. The reply's room is
    an amount, not a share. In a window too small for that, the reply and the results share what the prompt's `fixed`
    part (instructions, tools, the question) leaves: split without it, long instructions took the prompt's whole half
    and each result was cleared before it was read."""
    trigger = min(settings.prompt_tokens, max(window - settings.reply_tokens, (window + fixed) // 2))
    low = max(int(trigger * settings.low_water_share), int(fixed + settings.room_share * max(0, trigger - fixed)))
    return trigger, low


def _elided(args: dict[str, Any], over: int) -> dict[str, Any] | None:
    changed = {k: (f"[{len(json.dumps(v, default=str))} characters elided]"
                   if len(json.dumps(v, default=str)) > over else v) for k, v in args.items()}
    return changed if changed != args else None


@dataclass
class _Event:
    """One clearing event being worked out over a prompt of `size` characters; the marks are in characters too."""

    messages: list[AnyMessage]
    size: int
    trigger: float
    low: float
    settings: BudgetSettings
    ctx: RunContext | None
    done: Clearing = field(default_factory=lambda: {"stubs": {}, "reasoning": [], "inputs": {}, "reminder": {}})

    def __post_init__(self) -> None:
        self.last_reply = max((i for i, m in enumerate(self.messages) if isinstance(m, AIMessage)), default=-1)
        self.callers = {c.get("id"): (m, c) for m in self.messages if isinstance(m, AIMessage) for c in m.tool_calls}

    def reasoning(self) -> None:
        """The older replies' reasoning, oldest first."""
        thinking = [m for m in self.messages if isinstance(m, AIMessage) and m.id and has_reasoning(m)]
        for message in thinking[: max(0, len(thinking) - self.settings.keep_reasoning)]:
            if self.size <= self.low:
                return
            self.done["reasoning"].append(message.id)
            self.size -= prompt_chars([message]) - prompt_chars([without_reasoning(message)])

    def results(self, cleared: set[str]) -> None:
        """The oldest results. The latest `keep` the model has read, those it hasn't read yet and those it asked to
        see again go only when nothing else is left, and then no more than the prompt needs to fit."""
        found = [(i, m) for i, m in enumerate(self.messages) if isinstance(m, ToolMessage)]
        unread = sum(1 for i, _ in found if i > self.last_reply)
        for keep, goal in ((unread + (self.settings.keep or 0), self.low), (unread, self.trigger), (0, self.trigger)):
            for i, message in found[: max(0, len(found) - keep)]:
                if self.size <= goal:
                    return
                if message.id and message.id not in cleared and message.id not in self.done["stubs"] \
                        and message.name not in (self.settings.exclude_tools or []) \
                        and not (keep and message.name == "read_back"):
                    self._clear(message, read=i < self.last_reply)

    def _clear(self, message: ToolMessage, *, read: bool) -> None:
        s, ctx, most = self.settings, self.ctx, int(self.trigger * STUB_SHARE)
        stub = make_stub(message, ctx.results if ctx else None, ctx.display if ctx else DEFAULT_DISPLAY,
                         text_chars=min(s.stub_text_chars, most), figures_chars=min(s.stub_figures_chars, most),
                         read=read)
        saved = len(str(message.content)) - len(stub)
        if saved <= 0:
            return  # as short as its stub: it stays as it is
        self.done["stubs"][message.id] = stub
        self.size -= saved
        caller, made = self.callers.get(message.tool_call_id, (None, None))
        if caller is None or made is None or not caller.id:
            return
        if (short := _elided(made["args"], s.clear_inputs_over_chars)) is not None:
            self.done["inputs"].setdefault(caller.id, {})[message.tool_call_id] = short
            self.size -= len(str(made["args"])) - len(str(short))


class ContextBudget(AgentMiddleware[BudgetState, Any, Any]):
    """Keeps each prompt within its room in the window by clearing events re-applied identically."""

    state_schema = BudgetState

    def __init__(self, settings: BudgetSettings | None = None, *,
                 window: int | Callable[[], int] = DEFAULT_CONTEXT_TOKENS, counter: PromptCounter | None = None,
                 chars_per_token: float = CHARS_PER_TOKEN, reminder: Reminder | None = None) -> None:
        super().__init__()
        self.settings = settings or BudgetSettings()
        self.window = window
        self.counter = PrefilteredCounter(counter or ApproxCounter(chars_per_token))
        self.ratio = chars_per_token
        self.reminder = reminder

    def _marks(self, fixed: int = 0) -> tuple[int, int]:
        return marks(self.window() if callable(self.window) else self.window, self.settings, fixed)

    def _event(self, request: ModelRequest, messages: list[AnyMessage], clearings: Sequence[Clearing], count: int,
               *, full: bool = False) -> Clearing | None:
        """What to clear from a prompt of `count` tokens, or None when nothing must or can go. `full`: it did not fit,
        whatever the marks say. Sizes are characters, at this prompt's own characters a token."""
        system = [request.system_message] if request.system_message else []
        size = prompt_chars([*system, *messages], request.tools)
        per_token = size / max(1, count)
        question = question_at(messages)
        trigger, low = [int(count * self.settings.low_water_share)] * 2 if full else self._marks(
            int((size - prompt_chars(messages[question + 1:])) / per_token))
        if count <= trigger:
            return None
        ctx = _context(request)
        event = _Event(messages, size, trigger * per_token, low * per_token, self.settings, ctx)
        event.reasoning()
        event.results({mid for earlier in clearings for mid in earlier.get("stubs", {})})
        after = int(event.size / per_token)
        done = event.done
        if not (done["stubs"] or done["reasoning"]):
            return None
        if after > trigger:
            log.warning("the prompt is still over its room after clearing all it may: %d tokens of %d", after, trigger)
        if ctx is not None:
            ctx.emit("context.cleared", count=len(done["stubs"]), tokens_before=count, tokens_after=after)
            newest = next((m for m in reversed(messages) if isinstance(m, ToolMessage) and m.id), None)
            if self.reminder is not None and self.settings.reminder is not False and newest is not None \
                    and done["stubs"] and (text := self.reminder(ctx, self._results(messages, done))):
                done["reminder"][newest.id] = text
        return done

    @staticmethod
    def _results(messages: list[AnyMessage], event: Clearing) -> list[str]:
        return [rid for m in messages if isinstance(m, ToolMessage) and m.id in event["stubs"] for rid in result_ids(m)]

    def _earlier(self, request: ModelRequest) -> tuple[list[Clearing], list[AnyMessage]]:
        clearings: list[Clearing] = list(read(request.state, CLEARINGS, []))
        return clearings, apply_clearings(request.messages, clearings)

    def _after(self, request: ModelRequest, messages: list[AnyMessage], clearings: list[Clearing], count: int | None
               ) -> tuple[ModelRequest, list[Clearing] | None]:
        """The request to send for a prompt of `count` tokens (None: far from its room), and the clearings if new."""
        if count is not None and count > self._marks()[0]:
            event = self._event(request, messages, clearings, count)
            if event is not None:
                clearings = [*clearings, event]
                return request.override(messages=apply_clearings(request.messages, clearings)), clearings
        return request.override(messages=messages), None

    def _more_room(self, request: ModelRequest, clearings: list[Clearing], count: int
                   ) -> tuple[ModelRequest, list[Clearing]] | None:
        """The request again for a model whose window was full with `count` tokens; None: nothing is left to clear."""
        event = self._event(request, apply_clearings(request.messages, clearings), clearings, count, full=True) \
            if self.settings.enabled else None
        if event is None:
            return None
        log.warning("the model's window was full with about %d tokens: old results are cleared and it is asked once "
                    "more. If this happens often, set the model's `context_tokens`", count)
        clearings = [*clearings, event]
        return request.override(messages=apply_clearings(request.messages, clearings)), clearings

    @staticmethod
    def _respond(response: ModelResponse, clearings: list[Clearing] | None) -> Any:
        if clearings is None:
            return response
        return ExtendedModelResponse(model_response=response, command=Command(update={CLEARINGS: clearings}))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        clearings, messages = self._earlier(request)
        system = [request.system_message] if request.system_message else []
        trigger, _ = await asyncio.to_thread(self._marks)  # how large the window is may be asked of a slow server
        count = await self.counter.count_if_near([*system, *messages], request.tools, trigger) \
            if self.settings.enabled else None
        prepared, new = self._after(request, messages, clearings, count)
        try:
            return self._respond(await handler(prepared), new)
        except ContextOverflowError:
            sent = await self.counter.inner.count([*system, *prepared.messages], request.tools)
            again = self._more_room(request, new or clearings, sent)
            if again is None:
                raise
        return self._respond(await handler(again[0]), again[1])

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> Any:
        clearings, messages = self._earlier(request)
        system = [request.system_message] if request.system_message else []
        count = self._roughly([*system, *messages], request.tools) if self.settings.enabled else None
        prepared, new = self._after(request, messages, clearings, count)
        try:
            return self._respond(handler(prepared), new)
        except ContextOverflowError:
            again = self._more_room(request, new or clearings,
                                    self._roughly([*system, *prepared.messages], request.tools))
            if again is None:
                raise
        return self._respond(handler(again[0]), again[1])

    def _roughly(self, messages: Sequence[Any], tools: Sequence[Any]) -> int:
        return int(prompt_chars(messages, tools) / self.ratio)

    def before_agent(self, state: BudgetState, runtime: Any) -> dict[str, Any] | None:
        return {CLEARINGS: []}


def _context(request: ModelRequest) -> RunContext | None:
    try:
        return current(request.runtime)
    except Exception:
        return None
