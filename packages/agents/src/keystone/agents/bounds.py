"""What keeps a question in bounds: its time, how many calls each agent may make, and what the question and its person's
day may use (`keystone.agents.spending`). Out of time or calls, an agent finishes with what it has. Out of what it may
use, so does a member; the agent the person asked pauses and asks whether to go on, and finishes when they say no or
nobody is there.

It looks before each model call, so a run goes over by the calls under way and those it takes to finish."""

from __future__ import annotations

import time
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware import AgentState, ModelRequest, hook_config
from langchain.agents.middleware.types import PrivateStateAttr, ToolCallRequest
from langchain_core.messages import AIMessage, HumanMessage

from keystone.agents.answer_now import ALLOWED as FINISHING_TOOLS
from keystone.agents.answer_now import held
from keystone.agents.plans import stop_plans
from keystone.agents.spending import ALLOWED, PURSE, Purse, Reached, Spending, SpentUpError
from keystone.core.middleware import RequestMiddleware, ToolHandler, ToolOutcome, not_run, offered
from keystone.core.question import GO_ON as YES
from keystone.core.question import agreed
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec, OrchestratorSpec
from keystone.core.state import (
    DRAFT,
    EDITING,
    FINAL,
    FINISHING,
    LAST_TO_FINISH,
    REMINDER_NAME,
    SPENT_UP,
    SUBMITTING,
    read,
)
from keystone.core.words import phrase
from keystone.verify import Answer, Report, final_record
from keystone.verify.protocols import Issue

GRACE_S = 60
"""How long an agent may take to finish once its time is up, before the call that must be its last."""
PUT_AWAY = " Only tools that finish or work with what is held are left to you: the others are put away, not missing."
TIME_UP = "Time is up for this task: finish now with what you have, and say what is unfinished." + PUT_AWAY
CALLS_UP = ("You have made the {many} calls that this task may take: finish now with what you have, and say what is "
            "unfinished.") + PUT_AWAY
USED_UP = ("The limit on what this question may use is reached: finish now with what you hold, and say what is "
           "unfinished.{held}") + PUT_AWAY
SAID = " The person said: {said}"
GO_ON = "The person lets the work go on."
AGAIN = " A member that stopped early at the limit may be asked for the rest."
NOT_RUN = "Not run: {why}. Finish with what you have."
ASKED_ABOUT = "_limits_asked_about"
"""The service with the limits the person is being asked about."""
NEVER_FINISHED = phrase("I could not finish this within the limits of a question.")
NO = phrase("Answer with what there is")
QUESTION_USED = phrase("This question has used {}. Go on, for up to as much again?")
DAY_USED = phrase("Your questions of today have used {}. Go on, for up to as much again?")
AMOUNT = phrase("{used} of {limit}")
SHOWN = 20
"""Results that the person's app is told of when they are asked: what the run holds so far, the newest."""


class BoundsState(AgentState[Any]):
    keystone_finishing: NotRequired[Annotated[int | None, PrivateStateAttr]]
    """Model calls since the agent was told to finish, the next one included."""
    keystone_made: NotRequired[Annotated[tuple[int, int], PrivateStateAttr]]
    """Model calls and tool calls of the running question."""


class Bounds(RequestMiddleware[BoundsState]):
    state_schema = BoundsState

    def __init__(self, spec: AgentSpec, spending: Spending | None = None, *, helper: bool = False) -> None:
        """`helper`: for an agent inside `spec`'s own, as Deep Agents make them: it never asks the person."""
        super().__init__()
        self.spec = spec
        self.spending = spending if spending is not None and spending.on else None
        self.helper = helper

    def _is_top(self, ctx: RunContext) -> bool:
        return ctx.frame.depth == 0 and not self.helper

    def _ready(self, ctx: RunContext) -> None:
        """What the team below finds in the context, also where a run goes on in another process."""
        if self.spending is None or not self._is_top(ctx):
            return
        spending = self.spending
        ctx.services.setdefault(PURSE, Purse())
        ctx.services |= {ALLOWED: self.spec.limits, SPENT_UP: lambda: bool(spending.reached(ctx))}

    async def abefore_agent(self, state: BoundsState, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        if self.spec.limits.wall_seconds and ctx.deadline is None:
            ctx.deadline = time.monotonic() + self.spec.limits.wall_seconds
        return {FINISHING: None, "keystone_made": (0, 0)}

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state: BoundsState, runtime: Any) -> dict[str, Any] | None:
        if read(state, FINAL):  # it has handed in, and no model is called any more
            return None
        model, tools = state.get("keystone_made") or (0, 0)
        tools += len(_last_calls(state["messages"])) if model else 0
        found = await self._bounded(state, current(runtime), model, tools)
        return {"keystone_made": (model + 1, tools), **(found or {})}

    async def _bounded(self, state: BoundsState, ctx: RunContext, model: int, tools: int) -> dict[str, Any] | None:
        self._ready(ctx)
        if self.spending is not None:
            await self.spending.settle(ctx)
        left = ctx.time_left()
        if (calls := state.get(FINISHING)) is not None:
            if calls >= LAST_TO_FINISH:
                return self._given_up(ctx)
            late = left is not None and left < -GRACE_S
            return {FINISHING: LAST_TO_FINISH if late else calls + 1}
        if left is not None and left <= 0:
            return _finish(TIME_UP)
        for made, most, what in ((model, self.spec.limits.model_calls, "model"),
                                 (tools, self.spec.limits.tool_calls, "tool")):
            if most and made >= most:
                return _finish(CALLS_UP.format(many=f"{most} {what}"))
        if self.spending is not None and (reached := self.spending.reached(ctx)):
            return await self._used_up(ctx, self.spending, reached)
        ctx.services.pop(ASKED_ABOUT, None)
        return None

    def _given_up(self, ctx: RunContext) -> dict[str, Any]:
        """The end of an agent that was told to finish and didn't: whoever asked hears that, never nothing."""
        if self.helper:
            return {"jump_to": "end"}
        said = ctx.display.say(NEVER_FINISHED) if self._is_top(ctx) else NEVER_FINISHED
        target, obj = ("answer", Answer(summary=said)) if isinstance(self.spec, OrchestratorSpec) else (
            "report", Report(findings=[said]))
        return {"jump_to": "end", FINAL: final_record(
            target, obj, ctx, [Issue("limits", "", "it ended without an answer")])}

    async def _used_up(self, ctx: RunContext, spending: Spending, reached: list[Reached]) -> dict[str, Any] | None:
        purse: Purse = ctx.service(PURSE)
        if not self._is_top(ctx):
            purse.cut_short = True
            return _finish(USED_UP.format(held=""))
        asks = not ctx.alone and not (spending.config.at_day_limit == "stop" and any(r.per == "day" for r in reached))
        if not asks and not purse.spent.total.tokens:
            raise SpentUpError(f"the questions of today have used what they may ({_amounts(spending, reached)})",
                               fix="ask again tomorrow")
        said = ""
        if asks:
            # what they are asked now is what their answer counts for, whatever else is used up by then
            asked_about: list[Reached] = ctx.services.setdefault(ASKED_ABOUT, reached)
            yes, said = agreed(ctx, _question(spending, asked_about), YES, NO, themselves=True, about={
                "limits": [_public(spending, r) for r in asked_about], "spent": spending.facts(ctx),
                "so_far": [{"id": r.id, "source": r.source or r.kind} for r in ctx.results.all()[-SHOWN:]]})
            del ctx.services[ASKED_ABOUT]
            if yes:
                await spending.go_on(ctx, asked_about)
                again, purse.cut_short = purse.cut_short, False
                return _note(GO_ON + (AGAIN if again else "")) if again or said.casefold() != YES.casefold() else None
        ctx.emit("spending.limit_reached", reached=[_public(spending, r) for r in reached])
        stop_plans(ctx)
        return _finish(USED_UP.format(held=held(ctx)) + (SAID.format(said=said) if said and said != NO else ""))

    def prepared(self, request: ModelRequest) -> ModelRequest:
        """An agent that is to finish is offered only what helps it to, and with its last call only the handing in."""
        calls = read(request.state, FINISHING)
        if calls is None:
            return request
        last = calls >= LAST_TO_FINISH
        may = FINISHING_TOOLS if not last else (*SUBMITTING, *EDITING) if read(request.state, DRAFT) else SUBMITTING
        tools = [t for t in request.tools if offered(t) in may]
        return request.override(tools=tools, tool_choice="any" if tools and last else request.tool_choice)

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        ctx = current(request.runtime)
        self._ready(ctx)
        if request.state.get(FINISHING) is None or request.tool_call["name"] in FINISHING_TOOLS:
            return await handler(request)
        return not_run(request, NOT_RUN.format(why="the time, the calls or what this question may use is up"))

    async def aafter_agent(self, state: BoundsState, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        if self.spending is not None and self._is_top(ctx):
            await self.spending.settle(ctx)
            ctx.emit("run.spent", **self.spending.facts(ctx))
        return None


def _last_calls(messages: list[Any]) -> list[Any]:
    last = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
    return last.tool_calls if last is not None else []


def _note(text: str) -> dict[str, Any]:
    return {"messages": [HumanMessage(text, name=REMINDER_NAME)]}


def _finish(why: str) -> dict[str, Any]:
    return {**_note(why), FINISHING: 1}


def _amounts(spending: Spending, reached: list[Reached]) -> str:
    return ", ".join(spending.display.say(AMOUNT, used=spending.reads(r.what, r.used),
                                          limit=spending.reads(r.what, r.limit)) for r in reached)


def _question(spending: Spending, reached: list[Reached]) -> str:
    return spending.display.say(QUESTION_USED if reached[0].per == "question" else DAY_USED,
                                _amounts(spending, reached))


def _public(spending: Spending, one: Reached) -> dict[str, Any]:
    return {"per": one.per, "what": one.what, "used": one.used, "limit": one.limit,
            "reads": _amounts(spending, [one])}
