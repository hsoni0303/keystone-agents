"""Asking a member again: `ask_again(call, need)` goes on with a call that reported, or broke off. The member has what
it read and wrote, and its results keep their ids, so what was cited from the first report still holds and the new
results stand beside them (`sales1.p1`, then `sales1.p2`).

The calls are kept in the graph state of the agent people talk to: they are there after a wait, a crash and a restart,
and go with the chat. By default they end with the question; `within: chat` keeps a short record of each for the next
questions, which is carried like the chat's own earlier questions are: figures that were read again since, or too long
ago, are not used."""

from __future__ import annotations

from typing import Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.agents.frame import RESERVED
from keystone.agents.members import Team, call_member
from keystone.agents.plans import runs_step, takes_up
from keystone.agents.teamwork import Call, teamwork
from keystone.core.middleware import ToolHandler, ToolOutcome
from keystone.core.references import bare
from keystone.core.run import RunContext, current
from keystone.core.specs import OrchestratorSpec
from keystone.core.strict import Strict
from keystone.core.tooling import Runtime, own_tool

KEPT = "keystone_calls"
SHOWN_CHARS = 160
"""Characters of what a call was last asked, by which it is named to its lead."""
WORKS = ("{call} still works. It has your message and reads it before its next step; ask again once it has reported if "
         "its report leaves something open.")


class AskAgainArgs(Strict):
    call: str = Field(description="The call to go on with, as its report names it, such as sales1")
    need: str = Field(description="What you need beyond its report: say only what is new")


def ask_again_tool(parent: OrchestratorSpec, team: Team) -> BaseTool:
    rules = parent.together.ask_again if parent.together else None
    most = rules.rounds if rules else 0

    async def ask_again(call: str, need: str, runtime: Runtime) -> str:
        """Ask a member again about work it did: it still has everything it read and reported. Use it for a detail or a
        next step that builds on a report, or to go on after a call failed. For work that is new, use another call."""
        ctx = current(runtime)
        name = bare(call).split(".")[0]
        made = teamwork(ctx).under(ctx)
        found = made.get(name)
        if found is None:
            return f"There is no call '{name}' to go on with. There are: {', '.join(made) or 'none yet'}."
        if found.member not in {m.name for m in parent.member_refs()}:
            return f"{found.member} is no member any more: give the work to another one."
        if runs_step(ctx, name):
            ctx.mailbox.post(found.id, need)
            return WORKS.format(call=name)
        async with found.turn:
            if found.follow_ups >= most:
                return (f"{name} had all the follow-ups one question allows ({most}). Answer with what you have, or "
                        "give the open part to a new call.")
            outcome = await call_member(ctx, team, parent, found.member, need, name)
            found.follow_ups += 1
        takes_up(ctx, outcome)
        return outcome.content()

    return own_tool(ask_again, schema=AskAgainArgs)


class CallsState(AgentState[Any]):
    keystone_calls: NotRequired[dict[str, dict[str, Any]]]


class KeepsCalls(AgentMiddleware[CallsState, Any, Any]):
    """Keeps the calls of the whole team in the state of the agent people talk to."""

    state_schema = CallsState

    def __init__(self, keep: int = 0) -> None:
        super().__init__()
        self.keep = keep
        """How many calls stay for the chat's next questions."""

    @staticmethod
    def _load(ctx: RunContext, state: Any) -> None:
        """What the state has, where this process doesn't have it: a new question of the chat, or a run that goes on
        after a restart."""
        work = teamwork(ctx)
        if ctx.frame.depth or work.loaded:
            return
        work.loaded = True
        for id_, held in (state.get(KEPT) or {}).items():
            work.calls.setdefault(id_, Call(id_, **held))
            ctx.services.setdefault(RESERVED, set()).add(id_)

    def before_agent(self, state: CallsState, runtime: Any) -> dict[str, Any] | None:
        self._load(current(runtime), state)
        return None

    def before_model(self, state: CallsState, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        self._load(ctx, state)
        if ctx.frame.depth:
            return None
        now = {id_: _held(call) for id_, call in teamwork(ctx).calls.items() if _can_go_on(call)}
        return {KEPT: now} if now != (state.get(KEPT) or {}) else None

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        self._load(current(request.runtime), request.state)
        return await handler(request)

    def after_agent(self, state: CallsState, runtime: Any) -> dict[str, Any] | None:
        """The question is answered: of each call only its records stay, for as many calls as the chat keeps."""
        ctx = current(runtime)
        if ctx.frame.depth:
            return None
        ended = [(id_, call) for id_, call in teamwork(ctx).calls.items() if _can_go_on(call) and call.turns]
        ended.sort(key=lambda item: str(item[1].turns[-1].get("at")))
        return {KEPT: {id_: _held(call) | {"messages": [], "follow_ups": 0}
                       for id_, call in ended[max(0, len(ended) - self.keep):]} if self.keep else {}}


def _can_go_on(call: Call) -> bool:
    return (call.rules.ask_again is not None and call.status not in ("running", "waiting")) or call.lead is None


def _held(call: Call) -> dict[str, Any]:
    return {"member": call.member, "kind": call.kind, "asked": list(call.asked), "status": call.status,
            "error": call.error, "follow_ups": call.follow_ups, "messages": list(call.messages),
            "turns": list(call.turns)}


def calls_to_go_on_with(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What an agent is told of the calls that earlier questions of the chat left it."""
    left = {name: call for name, call in teamwork(ctx).under(ctx).items() if call.lead is None and call.turns}
    if not left:
        return None
    lines = [f"- {name} ({call.member}): {' '.join(call.asked[-1].split())[:SHOWN_CHARS]}"
             for name, call in left.items()]
    return "\n".join(["Calls of earlier questions that ask_again can go on with:", *lines])
