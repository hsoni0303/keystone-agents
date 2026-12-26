"""Actions that wait for the person. The request shows exactly what would run, and says when the run has read outside
content: text on a page or in a mail may be what asked for the action, and only the person can tell (G10, G13)."""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState, HumanInTheLoopMiddleware
from langchain.agents.middleware.human_in_the_loop import InterruptOnConfig
from langchain.agents.middleware.types import PrivateStateAttr, ToolCallRequest
from langchain_core.messages import AIMessage, ToolCall
from langchain_core.tools import BaseTool

from keystone.agents.filling import fill, unfilled
from keystone.agents.rules import THEIR_RULES
from keystone.agents.unattended import nobody_to_ask, unattended, withheld
from keystone.core.middleware import ToolHandler, ToolOutcome, not_run
from keystone.core.ruling import Rule, only_theirs, ruled
from keystone.core.run import RunContext, current
from keystone.core.sources import outside_sources
from keystone.core.specs import AgentSpec
from keystone.core.tooling import meta_of, parameters_of, writes
from keystone.core.words import phrase

ASKED_ABOUT = "keystone_asked_about"
SHOWN_SOURCES = 8
WOULD_RUN = phrase("{} would run with:")
READ_OUTSIDE = phrase("This run has read content from outside: {}. Check that this is what you asked for, and not "
                      "something that content asked for.")
AND_MORE = phrase("{sources} and {more} more")


def describe_action(tool_call: ToolCall, state: Any, runtime: Any) -> str:
    """What the person reads before deciding. The arguments stand as JSON in a code block, so nothing in them is
    rendered."""
    ctx = current(runtime)
    args = json.dumps(tool_call["args"], ensure_ascii=False, default=str)
    lines = [ctx.display.say(WOULD_RUN, tool_call["name"]), f"```json\n{args}\n```"]
    if sources := outside_sources(ctx):
        said = ", ".join(sources[:SHOWN_SOURCES])
        if len(sources) > SHOWN_SOURCES:
            said = ctx.display.say(AND_MORE, sources=said, more=len(sources) - SHOWN_SOURCES)
        lines.append(ctx.display.say(READ_OUTSIDE, said))
    return "\n\n".join(lines)


class AskedState(AgentState[Any]):
    keystone_asked_about: NotRequired[Annotated[list[str], PrivateStateAttr]]


class Decides(AgentMiddleware[AskedState, Any, Any]):
    """The step before `Approvals`: it fills in the references and settles which calls the person is asked about. The
    graph keeps both, so a rule that changes while the person decides doesn't change what they were asked."""

    state_schema = AskedState

    def __init__(self, approvals: Approvals) -> None:
        super().__init__()
        self.approvals = approvals

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self.approvals.decide(state, runtime)

    async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self.after_model(state, runtime)


class Approvals(HumanInTheLoopMiddleware):
    """LangChain's stop for approval, on what would really go out: references in the arguments are filled in first. A
    call with a reference that names nothing goes back to the agent, and the person is not asked."""

    def __init__(self, waits: Collection[str], acting: dict[str, dict[str, Any]], ruled: Collection[str] = ()) -> None:
        """`waits`: the tools the person is asked about. `acting`: those that act outside the run, with the schema of
        their arguments. `ruled`: every tool a person's standing rules can be about."""
        super().__init__(interrupt_on={name: InterruptOnConfig(
            allowed_decisions=["approve", "edit", "reject", "respond"], description=describe_action,
            when=lambda request: request.tool_call["id"] in (request.state.get(ASKED_ABOUT) or ()))
            for name in {*waits, *ruled}})
        self.waits, self.acting, self.ruled = frozenset(waits), acting, frozenset(ruled)

    def decide(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """The last message with its references filled in, and the calls in it that wait for the person."""
        ctx = current(runtime)
        asked = next((m for m in reversed(state["messages"]) if isinstance(m, AIMessage)), None)
        if asked is None or nobody_to_ask(ctx):
            return {ASKED_ABOUT: []}  # nobody to ask: `HeldBack` refuses the call
        calls: list[ToolCall] = [
            {**call, "args": fill(call["args"], self.acting[call["name"]], ctx.results, ctx.display)}
            if call["name"] in self.acting else call for call in asked.tool_calls]
        waits = {ASKED_ABOUT: [call["id"] for call in calls if self._asks(call, runtime)]}
        return waits if calls == asked.tool_calls else {
            **waits, "messages": [asked.model_copy(update={"tool_calls": calls})]}

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return super().after_model(state, runtime) if not nobody_to_ask(current(runtime)) else None

    async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self.after_model(state, runtime)

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        if wrong := self._wrong(request.tool_call, request.runtime):
            return not_run(request, "Not done: " + "; ".join(wrong))
        ctx, name = current(request.runtime), request.tool_call["name"]
        rule = self._rule(request.tool_call, ctx)
        if rule is not None and (rule.may == "never" or (rule.may == "ask" and nobody_to_ask(ctx))):
            why = "never to do this" if rule.may == "never" else "to ask them first, and nobody is there to ask"
            return not_run(request, f"Not done: the person's standing rule is {why}. Say so in the answer.")
        if rule is not None and rule.may == "allow" and name in self.waits and self._settled(ctx):
            ctx.emit("action.allowed", tool=name, rule=rule.id)
        return await super().awrap_tool_call(request, handler)

    def _rule(self, call: ToolCall, ctx: RunContext) -> Rule | None:
        return ruled(ctx.service(THEIR_RULES) or [], call["name"], call["args"]) if call["name"] in self.ruled else None

    def _asks(self, call: ToolCall, runtime: Any) -> bool:
        """Whether the person is asked about this call."""
        ctx = current(runtime)
        if self._wrong(call, runtime) or call["name"] in withheld(ctx):
            return False
        rule = self._rule(call, ctx)
        if rule is None:
            return call["name"] in self.waits
        if rule.may == "allow":
            return call["name"] in self.waits and not self._settled(ctx)
        return rule.may == "ask"

    @staticmethod
    def _settled(ctx: RunContext) -> bool:
        """Whether a standing yes is enough. In a run with nobody there it never is."""
        return only_theirs(ctx) and unattended(ctx) is None

    def _wrong(self, call: ToolCall, runtime: Any) -> list[str]:
        return unfilled(call["args"], current(runtime).results) if call["name"] in self.acting else []


def approval_middleware(spec: AgentSpec, tools: list[BaseTool], also: Sequence[str] = (), *, rules: bool = False
                        ) -> list[AgentMiddleware[Any, Any, Any]]:
    """The stop before each tool that writes, or that the agent's `approval:` names, and before the tools `also`.
    `rules`: people have standing rules, which can be about any tool that isn't keystone's own."""
    waits = [*also, *(t.name for t in tools if t.name in spec.approval or meta_of(t).approval == "required")]
    acting = {t.name: parameters_of(t) for t in tools if writes(t) and meta_of(t).kind != "keystone"}
    can_be_ruled = {*waits, *(t.name for t in tools if meta_of(t).kind != "keystone")} if rules else ()
    if not waits and not can_be_ruled:
        return []
    stops = Approvals(waits, acting, can_be_ruled)
    return [stops, Decides(stops)]  # after the model the last one works first
