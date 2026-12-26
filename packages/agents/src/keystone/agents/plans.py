"""Plans when they help: items (what the answer must cover), steps (which member, what is needed, what it depends
on), checked by code; ready steps run in parallel; a progress ledger records each step. The wait returns early when
something needs the orchestrator (a member's question, a steer, a failed step); finished steps are kept by id when
the plan is remade."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from langchain.agents.middleware import AgentMiddleware
from langchain_core.tools import BaseTool
from langgraph.errors import GraphBubbleUp
from pydantic import Field

from keystone.agents.board import moved
from keystone.agents.frame import reserve_call_id
from keystone.agents.ledger import FINISHED, Ledger, Plan, Step, check_plan, ledger
from keystone.agents.members import CallOutcome, Team, call_member
from keystone.agents.phases import AT_ONCE
from keystone.core.background import POLL_S
from keystone.core.check import call_prefixes
from keystone.core.run import RunContext, current
from keystone.core.specs import OrchestratorSpec
from keystone.core.state import PLANS, QUESTIONS, SETTLED
from keystone.core.strict import Strict
from keystone.core.tooling import Runtime, parse_fields, schema_tool
from keystone.core.views import text_of

LONGEST_WAIT_S = 600.0
"""How long `run_plan` waits before it says how the steps stand, for the lead to look at a plan that takes long."""


class Order(Strict):
    action: str
    step_id: str | None = None
    text: str | None = Field(None, description="redirect: the new instruction; answer: the person's answer")
    step: Step | None = Field(None, description="add_step: the step to add")


class ManageWork(Order):
    action: Literal["cancel", "redirect", "answer", "add_step", "wait"]


class ManageBoard(Order):
    action: Literal["cancel", "redirect", "answer", "add_step", "take", "wait"] = Field(description=(
        "`take`: make a step of what a member suggested (step_id: its id)"))


def _step_need(step: Step, book: Ledger) -> str:
    """A step's need with what the steps it depends on found, as they wrote it: the figures stay references, which
    `call_member` hands over with the results behind them."""
    found = [f"- step {dep} ({outcome.member}): {line}" for dep in step.depends_on
             if (outcome := book.outcomes.get(dep)) is not None for line in _findings(outcome)]
    return step.need + ("\n\nFrom earlier steps:\n" + "\n".join(found) if found else "")


def _findings(outcome: CallOutcome) -> list[str]:
    report = outcome.view().get("report")
    if not isinstance(report, dict):
        return [str(report)] if report else []
    parts = {k: v for k, v in report.items() if v and k not in ("claims", "findings")}
    return [*map(str, report.get("findings") or []),
            *(f"{k}: {text_of(v)}" for k, v in parts.items())]


def _remake(book: Ledger, plan: Plan, ctx: RunContext) -> dict[str, str]:
    """Put `plan` in place of the one before. A step it repeats (same id, member and dependencies, not in `redo`) keeps
    its report, or goes on if it still runs; every other running step is stopped. Returns what each kept step was
    asked, which may not be how the new plan words it."""
    before = {s.id: s for s in book.plan.steps} if book.plan else {}
    asked = {s.id: s for s in plan.steps}
    kept: dict[str, str] = {}

    def keeps(sid: str) -> bool:
        old, new = before.get(sid), asked[sid]
        return (old is not None and sid not in plan.redo and book.status.get(sid) in ("done", "running")
                and (old.member, sorted(old.depends_on)) == (new.member, sorted(new.depends_on))
                and all(keeps(d) for d in new.depends_on))

    for sid in asked:
        if keeps(sid):
            kept[sid] = book.asked.get(sid, before[sid].need)
    _stop(book, [sid for sid in book.tasks if sid not in kept])
    book.dropped |= {call for sid, call in book.calls.items() if sid not in kept}
    for held in (book.status, book.calls, book.outcomes, book.asked):
        for sid in [s for s in held if s not in kept]:
            del held[sid]
    book.reported &= set(kept)
    book.plan, book.made = plan, book.made + 1
    ctx.emit("plan.updated", version=book.made, plan=plan.model_dump(), kept=sorted(kept))
    return kept


def _stop(book: Ledger, step_ids: list[str]) -> None:
    for sid in step_ids:
        book.tasks.pop(sid).cancel()
        book.status[sid] = "cancelled"
        book.outcomes[sid] = CallOutcome(book.calls.get(sid, ""), "", "cancelled", error="stopped")


def _start(step: Step, book: Ledger, ctx: RunContext, team: Team, parent: OrchestratorSpec) -> None:
    call_id = reserve_call_id(ctx, call_prefixes(parent)[step.member])
    book.calls[step.id] = call_id
    book.status[step.id] = "running"
    book.asked[step.id] = step.need
    book.tasks[step.id] = asyncio.create_task(
        call_member(ctx, team, parent, step.member, _step_need(step, book), call_id=call_id, apart=True))


NEEDS_APPROVAL = ("not done: it needs the person's approval, and it runs in the background and can't wait for "
                  "one. Give that part to the member with delegate, or say in the answer that it was not done")


def _collect(book: Ledger) -> None:
    for step_id, task in list(book.tasks.items()):
        if task.done():
            call_id = book.calls.get(step_id, "")
            if task.cancelled():
                outcome = CallOutcome(call_id, "", "cancelled", error="cancelled")
            elif isinstance(task.exception(), GraphBubbleUp):
                outcome = CallOutcome(call_id, "", "failed", error=NEEDS_APPROVAL)
            else:
                outcome = task.result()
            book.outcomes[step_id] = outcome
            book.status[step_id] = outcome.status
            del book.tasks[step_id]


def _questions(ctx: RunContext) -> list[dict[str, Any]]:
    head = ctx.frame.under()
    return [q for q in ctx.service(QUESTIONS, []) if not q.get("seen") and str(q.get("call_id", "")).startswith(head)]


def runs_step(ctx: RunContext, call_id: str) -> bool:
    """Whether a call works now as a step of this agent's plan."""
    book = ledger(ctx)
    return any(book.calls.get(step) == call_id for step in book.tasks)


def takes_up(ctx: RunContext, outcome: CallOutcome) -> None:
    """A step that did not finish counts as done once its member, asked again, reports."""
    book = ledger(ctx)
    for step, call_id in book.calls.items():
        if call_id == outcome.call_id and outcome.status == "done" and book.status.get(step) in FINISHED[1:]:
            book.status[step], book.outcomes[step] = "done", outcome


def in_plan(ctx: RunContext) -> bool:
    """Whether a call, or one it was made for, is a step of a plan or one of many pieces: it works in the background,
    so it can't stop the run to ask the person."""
    plans: dict[str, Ledger] = ctx.service(PLANS, {})
    at_once: set[str] = ctx.service(AT_ONCE, set())
    frame = ctx.frame
    while (above := frame.parent) is not None:
        if frame.call_id in at_once:
            return True
        book, call = plans.get(above.call_id), frame.call_id.rpartition(".")[2]
        if book is not None and any(book.calls.get(step) == call for step in book.tasks):
            return True
        frame = above
    return False


def stop_plans(ctx: RunContext) -> None:
    """Cancel every running plan step of this run, nested leads' included; finished steps stay."""
    for book in ctx.service(PLANS, {}).values():
        _stop(book, list(book.tasks))


class PlanEnd(AgentMiddleware):
    """An agent that is done waits for no one: steps of its plan that still run are stopped with it."""

    async def aafter_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        book = ledger(current(runtime))
        _stop(book, list(book.tasks))
        return None


async def wait(ctx: RunContext, book: Ledger, team: Team, parent: OrchestratorSpec, timeout: float,
) -> dict[str, Any]:
    """Run ready steps until the plan finishes or something needs the orchestrator."""
    waited = 0.0
    while True:
        _collect(book)
        for step in book.ready():
            _start(step, book, ctx, team, parent)
        trouble = [s for s, st in book.status.items() if st in ("failed", "handoff") and s not in book.reported]
        questions = _questions(ctx)
        steer = ctx.mailbox.pending(ctx.frame.call_id)
        if trouble or questions or steer or (not book.tasks and not book.ready()) or waited >= timeout:
            break
        await asyncio.sleep(POLL_S)
        waited += POLL_S
    fresh = {s: book.outcomes[s].view() for s in book.outcomes if s not in book.reported}
    book.reported |= set(fresh)
    for q in questions:
        q["seen"] = True
    finished = book.plan is not None and all(book.status.get(s.id) in FINISHED for s in book.plan.steps)
    stuck = not finished and not book.tasks and not book.ready()
    status = ("finished" if finished else "needs_attention" if trouble or questions or steer else "stuck" if stuck
              else "running")
    out: dict[str, Any] = {"status": status, "steps": book.summary(), "reports": fresh}
    if questions:
        out["questions"] = [{k: q.get(k) for k in ("call_id", "question", "options", "assumption")} for q in questions]
    if steer:
        out["note"] = "The person sent a message; it is in your next turn."
    if trouble:
        out["replan"] = f"steps {', '.join(trouble)} did not finish; remake the plan (finished steps are kept)"
    elif stuck:
        out["replan"] = ("nothing runs and nothing can start: the blocked steps wait for one that did not finish. "
                         "Remake the plan (finished steps are kept), or answer and say what is not covered")
    return out


def plan_tools(parent: OrchestratorSpec, team: Team, wait_seconds: float = LONGEST_WAIT_S) -> list[BaseTool]:
    members = {m.name for m in parent.member_refs()}
    orders: type[Order] = ManageBoard if parent.together and parent.together.board else ManageWork

    async def make_plan(runtime: Runtime, **fields: Any) -> str:
        ctx = current(runtime)
        book = ledger(ctx)
        plan = parse_fields(Plan, fields)
        if isinstance(plan, str):
            return plan
        problems = check_plan(plan, members)
        if problems:
            return "Plan not accepted:\n" + "\n".join(f"- {p}" for p in problems)
        if book.made >= parent.plan.max_plans:
            return f"No more plans: {parent.plan.max_plans} were made. Answer with what has finished."
        _collect(book)
        kept = _remake(book, plan, ctx)
        moved(parent, ctx)
        out = {"accepted": True, "version": book.made, "kept": kept, "steps": book.summary()}
        if kept:
            out["note"] = ("kept steps answer what is said beside them, not a new wording: name a step in `redo` to "
                           "run it again")
        return json.dumps(out, ensure_ascii=False)

    async def run_plan(runtime: Runtime) -> str:
        ctx = current(runtime)
        book = ledger(ctx)
        if book.plan is None:
            return "No plan yet: call make_plan first."
        return json.dumps(await wait(ctx, book, team, parent, wait_seconds), ensure_ascii=False, default=str)

    async def manage_work(runtime: Runtime, **fields: Any) -> str:
        ctx = current(runtime)
        book = ledger(ctx)
        order = parse_fields(orders, fields)
        if isinstance(order, str):
            return order
        return await _manage(order, ctx, book, team, parent, members, wait_seconds)

    return [
        schema_tool("make_plan", "Make (or remake) the plan: the items the answer must cover and the steps that "
                    "cover them (member, what is needed, depends_on). Code checks it.", Plan, make_plan),
        schema_tool("run_plan", "Run the plan's ready steps (in parallel) and wait. Returns when the plan finishes "
                    "or something needs you: a member's question, a message from the person, a failed step.",
                    _NoArgs, run_plan),
        schema_tool("manage_work", "Change work in flight: cancel or redirect a running step, pass the person's "
                    "answer to a member that asked, add a step, or wait on the running steps.", orders,
                    manage_work),
    ]


class _NoArgs(Strict):
    pass


def _add_step(step: Step, book: Ledger, ctx: RunContext, parent: OrchestratorSpec, members: set[str]) -> str:
    assert book.plan is not None
    plan = book.plan.model_copy(update={"steps": [*book.plan.steps, step]})
    problems = check_plan(plan, members)
    if problems:
        return "Step not added:\n" + "\n".join(f"- {p}" for p in problems)
    book.plan = plan
    for suggestion in book.suggested:
        suggestion.taken |= suggestion.id == step.id
    moved(parent, ctx)
    return f"Step {step.id} added."


async def _manage(order: Order, ctx: RunContext, book: Ledger, team: Team, parent: OrchestratorSpec,
                  members: set[str], wait_seconds: float) -> str:
    call = book.calls.get(order.step_id or "")
    full = ctx.frame.under(call) if call else None
    if order.action == "cancel" and order.step_id in book.tasks:
        book.tasks[order.step_id].cancel()
        return f"Step {order.step_id} cancelled."
    state = book.status.get(order.step_id or "")
    if order.action in ("redirect", "answer") and full and state in FINISHED:
        return f"Step {order.step_id} has ended ({state}), so nobody would read it: add a step, or remake the plan."
    if order.action in ("redirect", "answer") and full and order.text:
        ctx.mailbox.post(full, order.text)
        if order.action == "answer":
            ctx.services.setdefault(SETTLED, []).append(order.text)
        return f"Passed to step {order.step_id} ({call})."
    if order.action == "add_step" and order.step is not None and book.plan is not None:
        return _add_step(order.step, book, ctx, parent, members)
    if order.action == "take":
        if book.plan is None:
            return "There is no plan to add it to: give what it needs to a member with delegate."
        found = next((s for s in book.suggested if s.id == order.step_id and not s.taken), None)
        if found is None or found.member is None:
            return ("No such suggestion." if found is None else "It names no member: use add_step and say who does it.")
        return _add_step(Step(id=found.id, member=found.member, need=found.need), book, ctx, parent, members)
    if order.action == "wait":
        return json.dumps(await wait(ctx, book, team, parent, wait_seconds), ensure_ascii=False, default=str)
    return f"Can't {order.action} {order.step_id or ''}: no such running step, or a field is missing."
