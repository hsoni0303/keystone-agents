"""Calling a member: one code path for `delegate`, plan steps and the router. Each call gets a stable id from its
place (`sales1`, `research1.web1`), its own frame, the person's question verbatim beside the request, and comes
back as the member's checked report with every reference prefixed by the call id. Any member kind can stand
behind it; kinds are a registry (`remote` is added by `keystone.a2a`)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.errors import GraphBubbleUp
from pydantic import Field, create_model

from keystone.agents.board import beside, moved, suggested_by
from keystone.agents.frame import call_id_for, reserve_call_id
from keystone.agents.graphs import APART, graph_for, last_text, run_graph
from keystone.agents.handover import hand_over
from keystone.agents.phases import STOPPABLE
from keystone.agents.slow import slow_work
from keystone.agents.teamwork import Call, rules_of, teamwork
from keystone.core.check import call_prefixes
from keystone.core.errors import KeystoneError, described
from keystone.core.fencing import fence
from keystone.core.plugins import Registry, registry
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec, GraphSpec, MemberRef, OrchestratorSpec
from keystone.core.state import ASKED_BEFORE, ASKED_BY_AGENT, FINAL, MOST_STEPS, NEED, REMOVED, SETTLED
from keystone.core.tooling import Runtime, messages_of, with_runtime
from keystone.verify.render import qualify_data


class Team(Protocol):
    """What member calls need from the builder."""

    def spec(self, name: str) -> AgentSpec: ...
    def compiled(self, spec: AgentSpec) -> Any: ...
    def build(self, spec: AgentSpec) -> Any: ...


MemberRunner = Callable[[AgentSpec, RunContext, str, Team], Awaitable[dict[str, Any]]]
MEMBER_KINDS: Registry[MemberRunner] = registry("member_kinds")
Status = Literal["done", "handoff", "failed", "cancelled", "waiting"]
STOPPED_BY_PERSON = "the person stopped this piece of work. Don't begin it again; answer with what there is"


@dataclass
class CallOutcome:
    call_id: str
    member: str
    status: Status
    final: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    round: int = 1
    """Which request to this call it answers: more than 1 once the member was asked again."""

    unanswered: list[dict[str, str]] = field(default_factory=list)
    """What it asked other members and was not told."""
    suggests: list[dict[str, Any]] = field(default_factory=list)
    """Further pieces of work it found needed."""

    def view(self) -> dict[str, Any]:
        """What the parent's model reads: the report with references prefixed, how each cited figure reads, flags."""
        data: dict[str, Any] = {"call": self.call_id, "member": self.member, "status": self.status,
                                **({"round": self.round} if self.round > 1 else {})}
        if self.status == "handoff":
            data["handoff"] = self.final.get("object")
        elif self.status in ("failed", "cancelled"):
            data["error"] = self.error
        else:
            data["kind"] = self.final.get("kind")
            data["report"] = qualify_data(self.final.get("object"), self.call_id)
            outside = set(self.final.get("outside") or [])
            reads = {f"{self.call_id}.{ref}": fence(text, ref) if ref in outside else text
                     for ref, text in (self.final.get("figures") or {}).items()}
            if reads:
                data["reads"] = reads
        if self.final.get("flags"):
            data["flags"] = self.final["flags"]
        if self.unanswered:
            data["unanswered"] = self.unanswered
        if self.suggests:
            data["suggests"] = self.suggests
        return data

    def content(self) -> str:
        return json.dumps(self.view(), ensure_ascii=False, default=str)


def members_of(parent: OrchestratorSpec, team: Team) -> dict[str, str]:
    """What each member of a team is for, by name."""
    return {m.name: (spec := team.spec(m.name)).description or spec.label or m.name for m in parent.member_refs()}


def brief(need: str, ctx: RunContext, others: Mapping[str, str] | None = None) -> str:
    """The request a member gets: what is needed, the person's words verbatim, what is already settled, and who else is
    on the team."""
    parts = [need.strip()]
    question = ctx.service("question")
    if question and question.strip() != need.strip():
        whose = "The question" if ctx.service(ASKED_BY_AGENT) else "The person's question, as they asked it"
        parts.append(f'{whose}: "{question.strip()}"\nYour part of it is the request '
                     "above; other parts go to other members.")
    settled = ctx.service(SETTLED) or []
    if settled:
        parts.append("Settled with the person:\n" + "\n".join(f"- {s}" for s in settled))
    if others:
        parts.append("The other members:\n" + "\n".join(f"- {name}: {what}" for name, what in others.items()))
    return "\n\n".join(parts)


@MEMBER_KINDS.register("worker")
@MEMBER_KINDS.register("orchestrator")
async def run_agent(spec: AgentSpec, ctx: RunContext, request: str, team: Team) -> dict[str, Any]:
    graph = graph_for(team.compiled(spec), ctx)
    ctx.services["spec"] = spec
    config = {"recursion_limit": MOST_STEPS}
    call = teamwork(ctx).of(ctx)
    if call is None or call.rules.ask_again is None:
        state = await graph.ainvoke({"messages": [HumanMessage(request)]}, context=ctx, config=config)
    else:
        state = await _kept(call, graph.astream(call.given(request, ctx.services["asked"]), context=ctx,
                                                config=config, stream_mode="values"))
    final: dict[str, Any] | None = state.get(FINAL)
    if final:
        return final
    text = last_text(state.get("messages", []))
    return {"kind": "text", "object": {"findings": [text]}, "text": text, "figures": {},
            "flags": ["the member stopped without a report"]}


async def _kept(call: Call, states: AsyncIterator[dict[str, Any]]) -> dict[str, Any]:
    """The state a member's graph ends with. The call keeps its conversation, also of one that broke off. One that waits
    for the person has not ended: its graph goes on from its own checkpoint."""
    state: dict[str, Any] = {}
    try:
        async for reached in states:
            state = reached
    except GraphBubbleUp:
        raise
    except BaseException:
        call.keep(state)
        raise
    call.keep(state)
    return state


@MEMBER_KINDS.register("graph")
async def run_graph_member(spec: AgentSpec, ctx: RunContext, request: str, team: Team) -> dict[str, Any]:
    if not isinstance(spec, GraphSpec):
        raise KeystoneError(f"'{spec.name}' is not a graph member")
    call = teamwork(ctx).of(ctx)
    if call is None or call.rules.ask_again is None:
        return (await run_graph(spec, [HumanMessage(request)], ctx))[0]
    asked = HumanMessage(request, id=uuid.uuid4().hex)
    if call.messages and spec.input.get("need", "messages") != "messages":  # it takes a text, and no conversation
        said = [f"{'You answered' if m.type == 'ai' else 'You were asked'}: {m.text}" for m in call.messages]
        sent: list[AnyMessage] = [HumanMessage("\n\n".join([*said, f"Now: {request}"]))]
    else:
        sent = [*call.messages, asked]
    final, added = await run_graph(spec, sent, ctx)
    call.messages = [*call.messages, asked, *added]
    return final


def _semaphore(ctx: RunContext, member: MemberRef, parent: OrchestratorSpec) -> asyncio.Semaphore:
    """A member with a limit of its own has that one; the others share the team's."""
    limit = member.max_parallel or parent.max_parallel
    semaphores: dict[str, asyncio.Semaphore] = ctx.services.setdefault("_member_semaphores", {})
    key = f"{ctx.frame.call_id}:{member.name if member.max_parallel else ''}"
    if key not in semaphores:
        semaphores[key] = asyncio.Semaphore(limit)
    return semaphores[key]


async def call_member(ctx: RunContext, team: Team, parent: OrchestratorSpec, member: str, need: str,
                      call_id: str | None = None, *, apart: bool = False) -> CallOutcome:
    """Run one member call under `ctx`'s frame and return its outcome (never raises for the member's faults). A member
    that waits for the person's approval pauses its callers too: the pause passes through here.
    `call_id` is reserved here unless the caller reserved it already (plans do, to address the running call). `apart`:
    it works in the background, beside others."""
    refs = {m.name: m for m in parent.member_refs()}
    if member not in refs:
        return CallOutcome("", member, "failed", error=f"'{member}' is not a member (members: {', '.join(refs)})")
    if ctx.frame.depth + 1 > parent.max_depth:
        return CallOutcome("", member, "failed", error=f"the team may nest {parent.max_depth} deep; this call would "
                                                       "go deeper")
    if member in (ctx.service(REMOVED) or ()):
        return CallOutcome("", member, "failed", error=f"the person removed '{member}' from their team")
    spec = team.spec(member)
    call_id = call_id or reserve_call_id(ctx, call_prefixes(parent)[member])
    child = ctx.child(spec.name, call_id, spec.kind)
    others = {name: what for name, what in members_of(parent, team).items() if name != member}
    child.services |= {NEED: need, "other_members": others, **({APART: True} if apart else {})}
    work = teamwork(ctx)
    call = work.begins(ctx, parent, child, need)
    child.services[ASKED_BEFORE] = call.asked[:-1] if call is not None else []
    again: dict[str, Any] = {"round": len(call.asked)} if call is not None and len(call.asked) > 1 else {}
    ctx.running_calls[child.frame.call_id] = member
    ctx.emit("delegation.started", call_id=call_id, member=member, need=need, **again)
    outcome: CallOutcome
    try:
        async with _semaphore(ctx, refs[member], parent):
            if call is not None:
                call.working = True
                moved(parent, ctx)
            given = hand_over(ctx, child, need)
            asked = child.services["asked"] = f"{need.strip()}\n\n{given}" if given else need
            request = brief(asked, ctx, others) + (beside(parent, ctx, call) if call is not None else "")
            final = await MEMBER_KINDS.get(spec.kind)(spec, child, request, team)
        status: Status = "handoff" if final.get("kind") == "handoff" else "done"
        outcome = CallOutcome(call_id, member, status, final, **again)
    except asyncio.CancelledError:
        outcome = CallOutcome(call_id, member, "cancelled", error="cancelled")
        raise
    except GraphBubbleUp:
        outcome = CallOutcome(call_id, member, "waiting")
        raise
    except Exception as exc:
        outcome = CallOutcome(call_id, member, "failed", error=described(exc), **again)
    finally:
        ctx.running_calls.pop(child.frame.call_id, None)
        ctx.mailbox.ended(child.frame.call_id)
        slow_work(ctx).drop(child.frame.call_id)
        if "outcome" in locals():
            ctx.emit("delegation.finished", call_id=call_id, member=member, status=outcome.status, **again)
            if call is not None:
                outcome.suggests = suggested_by(ctx, call_id)
                work.ends(call, outcome)
                moved(parent, ctx)
    return outcome


async def stoppable(ctx: RunContext, call_id: str, member: str, work: Coroutine[Any, Any, CallOutcome]) -> CallOutcome:
    """A member's work, which the person can stop by itself: the others go on, and the lead is told."""
    tasks: dict[str, asyncio.Task[CallOutcome]] = ctx.services.setdefault(STOPPABLE, {})
    full = ctx.frame.under(call_id)
    task = tasks[full] = asyncio.create_task(work)
    try:
        return await task
    except asyncio.CancelledError:
        if tasks.get(full) is task:  # the whole run is stopped
            raise
        return CallOutcome(call_id, member, "cancelled", error=STOPPED_BY_PERSON)
    finally:
        tasks.pop(full, None)


def stop_call(ctx: RunContext, call_id: str) -> bool:
    """Stop one member's work, or one piece. False when it isn't at work."""
    task = (ctx.service(STOPPABLE) or {}).pop(call_id, None)
    if task is None or task.done():
        return False
    task.cancel()
    return True


def _announce(ctx: RunContext, parent: OrchestratorSpec, messages: list[AnyMessage]) -> None:
    """Where the team works together, note every delegation of the lead's last message before the first one begins."""
    if rules_of(parent, ctx) is None or not messages or not isinstance(last := messages[-1], AIMessage):
        return
    prefixes = call_prefixes(parent)
    for made in last.tool_calls:
        member, need = made["args"].get("member"), made["args"].get("need")
        if made["name"] == "delegate" and member in prefixes and isinstance(need, str):
            teamwork(ctx).announce(ctx, parent, call_id_for(ctx, prefixes[member], made["id"]), member, need)


def delegate_tool(parent: OrchestratorSpec, team: Team) -> BaseTool:
    """`delegate(member, need)`: several calls in one message run in parallel."""
    names = tuple(m.name for m in parent.member_refs())
    lines = [f"- {name}: {what}" for name, what in members_of(parent, team).items()]
    member_type: Any = Literal[names]
    args = create_model("DelegateArgs", member=(member_type, Field(description="Which member")),
                        need=(str, Field(description="What you need from it: the question, its scope and what to "
                                                     "report. Say what is needed, never how to find it.")))

    async def delegate(member: str, need: str, runtime: Runtime) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        _announce(ctx, parent, messages_of(runtime))
        call_id = call_id_for(ctx, call_prefixes(parent)[member], runtime.tool_call_id)
        outcome = await stoppable(ctx, call_id, member, call_member(ctx, team, parent, member, need, call_id))
        return outcome.content(), {"call_id": outcome.call_id, "status": outcome.status}

    description = ("Give part of the work to a member and get its checked report back. Several delegate calls in "
                   "one reply run at the same time. Members:\n" + "\n".join(lines))
    return StructuredTool.from_function(coroutine=delegate, name="delegate", description=description,
                                        args_schema=with_runtime(args), response_format="content_and_artifact")
