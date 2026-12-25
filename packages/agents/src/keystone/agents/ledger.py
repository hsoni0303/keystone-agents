"""A plan and how far it is: items (what the answer must cover), steps (which member, what is needed, what it depends
on), and the progress of each step in one call of an orchestrator. Finished steps
are kept by id when the plan is remade."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from keystone.core.run import RunContext
from keystone.core.state import PLANS
from keystone.core.strict import Strict

if TYPE_CHECKING:
    from keystone.agents.members import CallOutcome

StepStatus = Literal["pending", "running", "waiting", "done", "handoff", "failed", "cancelled"]
FINISHED: tuple[StepStatus, ...] = ("done", "handoff", "failed", "cancelled")


class PlanItem(Strict):
    id: str = Field(description="Short id, e.g. i1")
    text: str = Field(description="One thing the answer must cover")


class Step(Strict):
    id: str = Field(description="Short id, e.g. s1")
    member: str
    need: str = Field(description="What is needed from the member, never how")
    depends_on: list[str] = Field(default_factory=list)
    covers: list[str] = Field(default_factory=list, description="The plan items this step answers")


class Plan(Strict):
    items: list[PlanItem]
    steps: list[Step]
    redo: list[str] = Field(default_factory=list, description="When remaking a plan: ids of steps to run again, "
                            "because what they need changed or their report fell short. Every other step with the same "
                            "id, member and dependencies keeps its report")


def check_plan(plan: Plan, members: set[str]) -> list[str]:
    """Every problem with a plan: unknown members, duplicate or unknown step ids, cycles, items no step covers."""
    problems = []
    ids = [s.id for s in plan.steps]
    if len(set(ids)) != len(ids):
        problems.append("step ids repeat")
    known = set(ids)
    for step in plan.steps:
        if step.member not in members:
            problems.append(f"step {step.id}: '{step.member}' is not a member ({', '.join(sorted(members))})")
        problems += [f"step {step.id} depends on unknown step {d}" for d in step.depends_on if d not in known]
    graph = {s.id: set(s.depends_on) for s in plan.steps}
    done: set[str] = set()
    while graph:
        ready = {k for k, deps in graph.items() if deps <= done}
        if not ready:
            problems.append(f"steps {', '.join(sorted(graph))} depend on each other in a cycle")
            break
        done |= ready
        graph = {k: v for k, v in graph.items() if k not in ready}
    covered = {i for s in plan.steps for i in s.covers}
    problems += [f"item {i.id} ('{i.text}') is covered by no step" for i in plan.items if i.id not in covered]
    return problems


@dataclass
class Suggestion:
    """A piece of work that a member found needed (`by`: its call). The lead takes it up, or leaves it."""

    id: str
    by: str
    need: str
    why: str
    member: str | None = None
    taken: bool = False


@dataclass
class Ledger:
    """One orchestrator call's plan and the progress of its steps."""

    plan: Plan | None = None
    made: int = 0
    status: dict[str, StepStatus] = field(default_factory=dict)
    calls: dict[str, str] = field(default_factory=dict)
    outcomes: dict[str, CallOutcome] = field(default_factory=dict)
    asked: dict[str, str] = field(default_factory=dict)
    tasks: dict[str, asyncio.Task[CallOutcome]] = field(default_factory=dict)
    reported: set[str] = field(default_factory=set)
    suggested: list[Suggestion] = field(default_factory=list)
    dropped: set[str] = field(default_factory=set)
    """Calls of steps that a remade plan has no more, or runs again."""

    def items(self) -> dict[str, str]:
        return {i.id: i.text for i in self.plan.items} if self.plan else {}

    def covered(self) -> set[str]:
        if self.plan is None:
            return set()
        return {i for s in self.plan.steps if self.status.get(s.id) == "done" for i in s.covers}

    def ready(self) -> list[Step]:
        if self.plan is None:
            return []
        return [s for s in self.plan.steps if self.status.get(s.id, "pending") == "pending"
                and all(self.status.get(d) == "done" for d in s.depends_on)]

    def stands(self, step: Step) -> str:
        """A step's status, or that it can't start: one it waits for did not finish."""
        state = self.status.get(step.id, "pending")
        blocked = state == "pending" and any(self.status.get(d) in FINISHED[1:] for d in step.depends_on)
        return "blocked" if blocked else state

    def summary(self) -> dict[str, Any]:
        return {s.id: {"member": s.member, "status": self.stands(s), "call": self.calls.get(s.id)}
                for s in (self.plan.steps if self.plan else [])}


def ledger(ctx: RunContext) -> Ledger:
    plans: dict[str, Ledger] = ctx.services.setdefault(PLANS, {})
    return plans.setdefault(ctx.frame.call_id, Ledger())


CLEARED_NAMED = 40
"""Cleared results that a reminder names."""


def plan_reminder(ctx: RunContext, cleared: list[str]) -> str | None:
    """What an agent still needs to know once older results were cleared from its prompt: how its plan stands and what
    can be read back, so finished work isn't done again."""
    book: Ledger | None = (ctx.services.get(PLANS) or {}).get(ctx.frame.call_id)
    steps = "; ".join(f"{sid} ({s['member']}): {s['status']}" + (f", held under {s['call']}" if s["call"] else "")
                      for sid, s in book.summary().items()) if book else ""
    if not steps and not cleared:
        return None
    return ("(Added by the system, not a tool's output: earlier results are shown shortened to save room"
            + (f": {', '.join(cleared[:CLEARED_NAMED])}" if cleared else "") + ". Nothing is lost: "
            "read_back brings any of them back and their references still resolve."
            + (f" The plan's steps now: {steps}." if steps else "") + ")")
