"""Slow tools beside the rest of the work (`slow:` on an agent, or `ToolMeta(slow=True)` on a tool). A call that isn't
back after a moment is answered with "still at work" and a name, and the agent goes on. What the call brings is read
before the next model call after it came, in a message of its own.

- Only tools that read. What asks the person, writes, delegates or finishes is always waited for.
- A result is held as every other: it is cited, checked and saved the same way.
- An answer is sent back once while something is still at work, for the agent to decide whether it needs it.
- Nothing goes on behind an agent that ended, paused for the person or was stopped. What was lost with that is named
  to the agent when it goes on, so that it can call again."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphBubbleUp

from keystone.agents.notes import unread_notes
from keystone.core.background import POLL_S, Background
from keystone.core.errors import KeystoneError, Location, Problem
from keystone.core.middleware import ToolHandler, ToolOutcome
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec
from keystone.core.state import REMINDER_NAME, STILL_AT_WORK, question_at
from keystone.core.tooling import Runtime, meta_of, own_tool, writes
from keystone.rag import KNOWLEDGE_TOOLS
from keystone.tools import build_tools

SLOW = "slow_work"
"""The service that holds what is at work, for the whole team."""
MARK = "keystone_slow"
"""On the message that says a call is at work, and on the one with its result: the call's name."""
WAIT = "wait_for_results"
ARGS_SHOWN = 160
"""Characters of a call's arguments that it is named with."""

BEGUN = ("{tool} is still at work, as {name}. Its result comes to you by itself once it is there: go on with what does "
         "not need it. With nothing else to do, call " + WAIT + ".")
CAME = "The result of {name}, {call}:\n{text}"
LOST = ("{name}, {call}, was cut off when the work was interrupted, and brought nothing. Call the tool again if you "
        "still need it.")
ASKS = "it has to ask the person something first. Call it again: this time it is waited for."
UNFINISHED = ("{named} still at work. If your answer needs what comes, call " + WAIT + " first. If it doesn't, hand it "
              "in again as it is.")


@dataclass
class Work:
    name: str
    tool: str
    args: dict[str, Any]
    task: asyncio.Task[ToolOutcome]
    since: float = field(default_factory=time.monotonic)
    behind: bool = False
    """The agent went on without it."""

    @property
    def call(self) -> str:
        return _call(self.tool, self.args)


@dataclass
class SlowWork:
    """What the slow tools of a run's agents are doing, by the agent's call id and the tool call's."""

    tasks: Background = field(default_factory=Background)
    works: dict[str, dict[str, Work]] = field(default_factory=dict)
    waited_for: set[str] = field(default_factory=set)
    """Tools that turned out to ask the person."""

    def of(self, ctx: RunContext) -> dict[str, Work]:
        return self.works.setdefault(ctx.frame.call_id, {})

    def drop(self, call_id: str) -> None:
        """An agent's call is over: end what is still at work for it."""
        for work in self.works.pop(call_id, {}).values():
            work.task.cancel()

    async def end(self) -> None:
        self.works.clear()
        await self.tasks.cancel()


def slow_work(ctx: RunContext) -> SlowWork:
    found: SlowWork = ctx.services.setdefault(SLOW, SlowWork())
    return found


def may_be_slow(tool: BaseTool) -> bool:
    """Whether an agent may go on without a tool: it reads, and gives what is held."""
    meta = meta_of(tool)
    return not writes(tool) and not meta.needs_person and (meta.kind != "keystone" or meta.holds)


def slow_among(spec: AgentSpec, tools: Iterable[BaseTool]) -> dict[str, BaseTool]:
    """The agent's slow tools: those its settings name, and those marked slow by who made them."""
    named = set(spec.slow.tools) if spec.slow is not None else set()
    return {t.name: t for t in tools if (t.name in named or meta_of(t).slow) and may_be_slow(t)
            and t.name not in spec.approval}


def slow_problems(agents: Mapping[str, AgentSpec], defined: Mapping[str, Any]) -> list[Problem]:
    """Tools that `slow:` names in vain. What a server or a middleware brings is not known here."""
    found = []
    for name, spec in agents.items():
        known = _known(spec, defined) if spec.slow is not None else {}
        for tool in spec.slow.tools if spec.slow is not None else []:
            if known.get(tool, True) and (tool in known or spec.mcp or spec.middleware):
                continue
            why = "can't be left at work: it writes, asks or finishes" if tool in known else "is no tool it has"
            found.append(Problem(code="agents.slow_tool", message=f"{name}: '{tool}' under `slow` {why}",
                                 fix="name tools of the agent that only read",
                                 location=Location(path=f"agents.{name}.slow")))
    return found


def _known(spec: AgentSpec, defined: Mapping[str, Any]) -> dict[str, bool]:
    """The agent's tools by name, and whether each may be left at work. One that is made with the agent, or named
    wrongly, may: another check says so."""
    known = dict.fromkeys((*spec.tool_names(), *(KNOWLEDGE_TOOLS if spec.knowledge else [])), True)
    for ref in spec.tools:
        try:
            known |= {t.name: may_be_slow(t) for t in build_tools([ref], dict(defined))}
        except KeystoneError:
            continue
    return known


class SlowTools(AgentMiddleware):
    def __init__(self, names: Iterable[str], after_seconds: float) -> None:
        super().__init__()
        self.names, self.after = frozenset(names), after_seconds

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        ctx = current(request.runtime)
        work, tool, id_ = slow_work(ctx), request.tool_call["name"], request.tool_call["id"] or ""
        if tool not in self.names or tool in work.waited_for:
            return await handler(request)
        mine = work.of(ctx)
        if id_ not in mine:  # a step that is run again finds what it began
            mine[id_] = Work(_next_name(mine, request.state["messages"]), tool,
                             dict(request.tool_call.get("args") or {}), work.tasks.start(_run(handler, request)))
        this = mine[id_]
        try:
            await asyncio.wait({this.task}, timeout=self.after)
        except asyncio.CancelledError:
            mine.pop(id_, None)
            this.task.cancel()
            raise
        if this.task.done():
            del mine[id_]
            return this.task.result()
        this.behind = True
        ctx.emit("tool.left_at_work", name=this.name, tool=tool)
        return ToolMessage(BEGUN.format(tool=tool, name=this.name), tool_call_id=id_, name=tool,
                           additional_kwargs={MARK: this.name})

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        self._ready(current(runtime))
        return None

    async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """What came meanwhile is read now. It is saved before the graph's checkpoint names it."""
        ctx = current(runtime)
        self._ready(ctx)
        work, mine = slow_work(ctx), slow_work(ctx).of(ctx)
        found, update = _lost(state["messages"], {w.name for w in mine.values()}), dict[str, Any]()
        for id_, one in [(i, w) for i, w in mine.items() if w.behind and w.task.done()]:
            del mine[id_]
            text, more = _brought(one, work)
            update |= more
            found.append(_message(CAME.format(name=one.name, call=one.call, text=text), one.name))
            ctx.emit("tool.came_back", name=one.name, tool=one.tool, seconds=round(time.monotonic() - one.since, 1))
        if not found:
            return None
        if ctx.keeper is not None:
            await ctx.keeper.save()
        return {**update, "messages": found}

    async def aafter_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        slow_work(ctx).drop(ctx.frame.call_id)
        return None

    @staticmethod
    def _ready(ctx: RunContext) -> None:
        """What a draft is checked by: it is asked of the agent at work, so each has its own."""
        ctx.services[STILL_AT_WORK] = lambda: _unfinished(ctx)


async def _run(handler: ToolHandler, request: ToolCallRequest) -> ToolOutcome:
    return await handler(request)


def _behind(ctx: RunContext) -> list[Work]:
    return [w for w in slow_work(ctx).of(ctx).values() if w.behind]


def _unfinished(ctx: RunContext) -> str | None:
    """What an agent that wants to end is told of what is still at work for it, or has come unread."""
    return UNFINISHED.format(named=_named(there)) if (there := _behind(ctx)) else None


def _named(works: Sequence[Work]) -> str:
    return ", ".join(f"{w.name} ({w.tool})" for w in works) + (" is" if len(works) == 1 else " are")


def _brought(work: Work, all_: SlowWork) -> tuple[str, dict[str, Any]]:
    """What a call brought: its text, and what else it changes in the agent's state."""
    if work.task.cancelled():
        return "it was stopped.", {}
    if (failed := work.task.exception()) is not None:
        if isinstance(failed, GraphBubbleUp):  # nobody can be asked from here
            all_.waited_for.add(work.tool)
            return ASKS, {}
        raise failed
    done = work.task.result()
    if isinstance(done, ToolMessage):
        return done.text, {}
    update = dict(done.update) if isinstance(done.update, Mapping) else {}
    said = [m.text for m in update.pop("messages", []) if isinstance(m, ToolMessage)]
    return "\n".join(said), update


def _lost(messages: Sequence[AnyMessage], at_work: set[str]) -> list[AnyMessage]:
    """Calls of this question that are at work by what the chat says, and are not: the run was interrupted."""
    since = messages[question_at(messages) + 1:]
    came = {m.additional_kwargs.get(MARK) for m in since if isinstance(m, HumanMessage)}
    calls = {c["id"]: c for m in since for c in getattr(m, "tool_calls", None) or []}
    return [_message(LOST.format(name=name, call=_call(str(m.name), calls.get(m.tool_call_id, {}).get("args") or {})),
                     name)
            for m in since if isinstance(m, ToolMessage) and (name := m.additional_kwargs.get(MARK))
            and name not in came and name not in at_work]


def _next_name(mine: Mapping[str, Work], messages: Sequence[AnyMessage]) -> str:
    """Not like the id of a result (`w1` is a web page's): nothing can be cited by it."""
    since = messages[question_at(messages) + 1:]
    given = {w.name for w in mine.values()} | {m.additional_kwargs.get(MARK) for m in since}
    return next(name for n in range(1, len(given) + 2) if (name := f"job{n}") not in given)


def _message(text: str, name: str) -> HumanMessage:
    return HumanMessage(text, name=REMINDER_NAME, additional_kwargs={MARK: name})


def _call(tool: str, args: Mapping[str, Any]) -> str:
    said = json.dumps(args, ensure_ascii=False, default=str)
    return f"{tool} {said if len(said) <= ARGS_SHOWN else said[:ARGS_SHOWN] + '…'}"


async def wait_for_results(runtime: Runtime) -> str:
    """Wait."""
    ctx = current(runtime)
    while True:
        await asyncio.sleep(POLL_S)  # a slow call made in the same message has begun by then
        works = list(slow_work(ctx).of(ctx).values())
        if not works:
            return "Nothing is at work."
        if came := [w for w in works if w.task.done()]:
            return f"There: {', '.join(w.name for w in came)}. Read on."
        if ctx.mailbox.pending(ctx.frame.call_id) or unread_notes(ctx):
            return f"A message came first. {_named(works)} still at work."
        left = ctx.time_left()
        if ctx.stop.asked or (left is not None and left <= 0):
            return f"No more time to wait. {_named(works)} still at work."


def wait_tool(slow: Iterable[str]) -> BaseTool:
    return own_tool(wait_for_results, description=(
        f"Wait until something you left at work is there. Slow tools of yours: {', '.join(sorted(slow))}. Call them "
        "early and several at once, do what does not need them meanwhile, and wait only when nothing else is left."))
