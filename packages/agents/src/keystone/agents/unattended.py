"""Runs with nobody there: a standing agent's, at three in the morning. Such a run works like any other, with three
differences, all kept by code. What needs a person, or changes something outside the chat, is neither offered nor done,
whichever agent of the team asks for it. What was read before the run began is out of its sight, so that every figure
it gives is read anew. And its model calls let those of people go first."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, datetime
from typing import Any

from langchain.agents.middleware import AgentState, ModelRequest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.tools import BaseTool
from pydantic import AwareDatetime, Field

from keystone.core.middleware import RequestMiddleware, ToolHandler, ToolOutcome, not_run, offered
from keystone.core.results import InMemoryResultStore, Result
from keystone.core.run import UNATTENDED, RunContext, current
from keystone.core.strict import Strict
from keystone.core.tooling import meta_of, writes
from keystone.tools import DRAFT_TOOLS, REQUEST_TOOLS

NOBODY_THERE = """You work on this by yourself, at a set time or because something happened: the person is not there and
reads your answer later.
- Nobody can answer a question. Where something is open, take the likeliest reading and say which one you took.
- Read every figure anew: what earlier answers in this chat say is out of date.
- Give the figures as they are now. What moved since the last time is worked out by code and shown with your answer: you
  don't have the earlier figures and need not say so.
- You can't change, send or order anything. If something should be done, say what, for the person to decide."""


GIVEN_AGAIN = """- Your answer is given again on later days, word for word, with that day's figures. Say what was asked
  and no more, in words that are true whatever the figures are. Every figure and name is a reference, a comparison is
  also stated in `claims`, and there is no judgement, cause or advice that rests on today's figures."""
NOT_GIVEN = "  Your last answer could not be given again: {why}. Leave such things out, or state them in `claims`."


class Unattended(Strict):
    """What makes a run one with nobody there. It goes with the run when another server takes it over."""

    since: AwareDatetime
    """When the run began: what was read before is not used."""
    why: str = ""
    """Why it runs now."""
    about: list[str] = Field(default_factory=list)
    """The places of what it runs for (`Cause.about`)."""
    drafts: bool = False
    """It may draft requests, mails and events, which then wait for the person."""
    repeated: bool = False
    """Code will give its answer again, with new figures in the same words."""
    not_repeated: str = ""
    """Why its last answer could not be."""
    today: date | None = None

    def apply(self, ctx: RunContext) -> RunContext:
        ctx.services |= {UNATTENDED: self, "priority": "background"} | ({"today": self.today} if self.today else {})
        ctx.store = FreshResults(self.since)
        return ctx

    def as_props(self) -> dict[str, Any]:
        """As a request to the server carries it."""
        return {"keystone": {UNATTENDED: self.model_dump(mode="json")}}


def asked_alone(props: Any) -> Unattended | None:
    """What a request says of a run with nobody there. Whoever sends it, it can only take something away."""
    said = props.get("keystone") if isinstance(props, dict) else None
    return Unattended.model_validate(said[UNATTENDED]) if isinstance(said, dict) and UNATTENDED in said else None


def unattended(ctx: RunContext) -> Unattended | None:
    found: Unattended | None = ctx.service(UNATTENDED)
    return found


def nobody_there(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the goal of such a run (a context provider)."""
    alone = unattended(ctx)
    if alone is None:
        return None
    said = [NOBODY_THERE]
    if alone.repeated:
        said.append(GIVEN_AGAIN)
        if alone.not_repeated:
            said.append(NOT_GIVEN.format(why=alone.not_repeated))
    if alone.why:
        said.append(f"Why now: {alone.why}")
    return "\n".join(said)


class FreshResults(InMemoryResultStore):
    """Results in which those read before `since` can't be found. They stay the chat's, under their ids."""

    def __init__(self, since: datetime) -> None:
        super().__init__()
        self.since = since

    def _old(self, result: Result) -> bool:
        return result.measured_at is not None and result.measured_at < self.since

    def get(self, rid: str) -> Result | None:
        found = super().get(rid)
        return None if found is None or self._old(found) else found

    def ids(self) -> list[str]:
        return [rid for rid in super().ids() if self.get(rid) is not None]


class HeldBack(RequestMiddleware[AgentState[Any]]):
    """Keeps an agent of a run with nobody there from its tools that need a person or change something outside. It
    judges each tool as it is offered and again as it is called, so a tool that another middleware brings, or a call the
    model makes up, is held back too."""

    def __init__(self, waits: Collection[str] = (), outside_files: Collection[str] = ()) -> None:
        """`waits`: the agent's tools that wait for approval; `outside_files`: its file tools that change files kept
        outside the chat."""
        super().__init__()
        self.names = {*waits, *outside_files}

    def _held(self, name: str, tool: Any, alone: Unattended) -> bool:
        if name in self.names or (isinstance(tool, BaseTool) and (writes(tool) or meta_of(tool).needs_person)):
            return True
        return name in REQUEST_TOOLS | DRAFT_TOOLS and not alone.drafts

    def prepared(self, request: ModelRequest) -> ModelRequest:
        alone = unattended(current(request.runtime))
        if alone is None:
            return request
        return request.override(tools=[t for t in request.tools if not self._held(offered(t), t, alone)])

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        alone, name = unattended(current(request.runtime)), request.tool_call["name"]
        if alone is None or not self._held(name, request.tool, alone):
            return await handler(request)
        return not_run(request, f"Not done: {name} needs the person, and nobody is there in this run. Say in your "
                                "answer what should be done, for them to decide.")
