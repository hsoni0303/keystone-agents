"""The middleware every keystone agent runs with: it puts the agent's spec in its frame, keeps the run's results in
graph state (so a checkpointed chat keeps them), notes the person's question for members, and emits start and finish
events."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage

from keystone.agents.phases import AT_ONCE, PIECES, STOPPABLE
from keystone.agents.slow import SLOW, SlowWork
from keystone.agents.teamwork import TEAMWORK, TeamWork
from keystone.core.middleware import ToolHandler, ToolOutcome
from keystone.core.question import TOLD
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec
from keystone.core.state import (
    ASKED_BY_AGENT,
    ELSEWHERE,
    FINAL,
    INSTRUCTIONS,
    PAGES_READ,
    PLANS,
    QUESTIONS,
    RESULTS,
    SENT,
    SETTLED,
    SHUT_SITES,
    SKILLS_READ,
    STILL_OURS,
    by_agent,
    question_at,
)
from keystone.core.tooling import meta_of, writes
from keystone.core.views import SMALL_ROWS

RESERVED = "_reserved_calls"
"""The service with every call id that was given out."""
TOOL_CALLS = "_tool_calls"
"""The service with the call id that each tool call of the run stands for."""
WRITES = "_writes"
"""The service with every write the run began, and what it answered."""
SHARED: dict[str, type] = {QUESTIONS: list, SETTLED: list, PLANS: dict, RESERVED: set, TOOL_CALLS: dict,
                           "_member_semaphores": dict, "reads": dict, PAGES_READ: list, SKILLS_READ: list,
                           SHUT_SITES: set, WRITES: dict, ELSEWHERE: dict, TOLD: list, SENT: list,
                           TEAMWORK: TeamWork, SLOW: SlowWork, PIECES: dict, AT_ONCE: set, STOPPABLE: dict}
"""Run-wide containers made at the top, so every member's copy of the services shares them."""

CUT_SHORT = ("This action was cut short while it ran, so whether it was done is not known. It is not run again. "
             "Check with a read if you can, and tell the person.")
"""What a write answers that had begun when its process ended."""


class FrameState(AgentState[Any]):
    keystone_results: NotRequired[dict[str, Any]]
    keystone_final: NotRequired[dict[str, Any] | None]


class RunFrame(AgentMiddleware[FrameState, Any, Any]):
    state_schema = FrameState

    def __init__(self, spec: AgentSpec, instructions: Sequence[str] = (), *, small_list_rows: int = SMALL_ROWS) -> None:
        super().__init__()
        self.spec, self.instructions = spec, list(instructions)
        self.small_list_rows = small_list_rows

    @property
    def name(self) -> str:
        return f"RunFrame[{self.spec.name}]"

    def _ready(self, ctx: RunContext) -> None:
        """What the agent's tools and checks find in the context. A run that goes on in another process enters in the
        middle, with a context that nobody set up."""
        ctx.services |= {"spec": self.spec, INSTRUCTIONS: self.instructions,
                         "small_list_rows": self.small_list_rows}
        if ctx.frame.depth == 0:
            ctx.services["entry"] = self.spec.name
            if (ctx.frame.agent, ctx.frame.kind) != (self.spec.name, self.spec.kind):
                ctx.frame = replace(ctx.frame, agent=self.spec.name, kind=self.spec.kind)
            for key, kind in SHARED.items():
                ctx.services.setdefault(key, kind())
            ctx.services.setdefault("_call_lock", threading.Lock())

    def before_agent(self, state: FrameState, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        self._ready(ctx)
        held = state.get(RESULTS)
        if held and ctx.frame.depth == 0:
            ctx.store.load(held)
        asked = question_at(state["messages"])
        if ctx.frame.depth == 0 and asked >= 0:
            person = state["messages"][asked]
            ctx.services |= {"question": str(person.text), ASKED_BY_AGENT: by_agent(person)}
        ctx.emit("agent.started", agent=self.spec.name, kind=self.spec.kind)
        return None

    def before_model(self, state: FrameState, runtime: Any) -> dict[str, Any] | None:
        self._ready(current(runtime))
        return None

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        """What the tool brought is saved before the graph's checkpoint names it. A write is never stopped halfway:
        work that is cancelled meanwhile stops once the write is done."""
        ctx = current(request.runtime)
        self._ready(ctx)
        if ctx.keeper is not None:
            await ctx.keeper.goes_on()
        try:
            if request.tool is None or not writes(request.tool):
                return await handler(request)
            return await self._written(request, handler, ctx)
        finally:
            if ctx.keeper is not None:
                await ctx.keeper.save()

    @staticmethod
    async def _written(request: ToolCallRequest, handler: ToolHandler, ctx: RunContext) -> ToolOutcome:
        """A write, noted before it begins and with what it answered: a run that goes on from before it is given that
        answer, and never does the write a second time, unless the tool says that this is one and the same."""
        writes_of_run: dict[str, str | None] = ctx.services.setdefault(WRITES, {})
        this = f"{ctx.frame.call_id}:{request.tool_call['id']}"
        again = request.tool is not None and meta_of(request.tool).repeatable
        if this in writes_of_run and not (again and writes_of_run[this] is None):
            said = writes_of_run[this]
            return ToolMessage(CUT_SHORT if said is None else said, tool_call_id=request.tool_call["id"],
                               name=request.tool_call["name"], status="error" if said is None else "success")
        await _ours(ctx)
        writes_of_run[this] = None
        if ctx.keeper is not None:
            await ctx.keeper.save()
            await _ours(ctx)  # saving waits for a database that is away, and another server may have the run since
        work = asyncio.ensure_future(handler(request))
        try:
            done = await asyncio.shield(work)
        except asyncio.CancelledError:
            await asyncio.wait({work})
            if not work.cancelled() and work.exception() is None:
                writes_of_run[this] = _said(work.result())
            raise
        except BaseException:
            del writes_of_run[this]
            raise
        writes_of_run[this] = _said(done)
        return done

    def after_agent(self, state: FrameState, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        final = state.get(FINAL) or {}
        ctx.emit("agent.finished", agent=self.spec.name, kind=final.get("kind"), flags=final.get("flags", []))
        return {RESULTS: ctx.store.dump()} if ctx.frame.depth == 0 and ctx.keeper is None else None


async def _ours(ctx: RunContext) -> None:
    """Stop here when another server goes on with the run: it does the write, or knows that it was begun."""
    ours = ctx.service(STILL_OURS)
    if ours is not None and not await ours():
        raise asyncio.CancelledError


def _said(done: ToolOutcome) -> str:
    return done.text if isinstance(done, ToolMessage) else "done"


def reserve_call_id(ctx: RunContext, prefix: str) -> str:
    """The next call id for `prefix` under this frame (`sales1`, `sales2`): after every id already held or running,
    so a resumed run keeps its ids."""
    lock = ctx.services.setdefault("_call_lock", threading.Lock())
    with lock:
        reserved: set[str] = ctx.services.setdefault(RESERVED, set())
        scope = ctx.frame.under()
        local = {rid[len(scope):].split(".", 1)[0] for rid in ctx.store.ids() if rid.startswith(scope)}
        local |= {c[len(scope):] for c in reserved if c.startswith(scope) and "." not in c[len(scope):]}
        n = 1
        while f"{prefix}{n}" in local:
            n += 1
        call_id = f"{prefix}{n}"
        reserved.add(scope + call_id)
        return call_id


def call_id_for(ctx: RunContext, prefix: str, tool_call_id: str | None) -> str:
    """The call id of one tool call. A tool call that paused for the person runs again from its start when the run
    goes on: it keeps its id, and with it the results its member already holds."""
    made: dict[str, str] = ctx.services.setdefault(TOOL_CALLS, {})
    key = f"{ctx.frame.call_id}:{tool_call_id}"
    if tool_call_id is None or key not in made:
        made[key] = reserve_call_id(ctx, prefix)
    return made[key]
