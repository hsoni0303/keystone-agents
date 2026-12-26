"""Runs with nobody there: a standing agent's, at three in the morning. Such a run works like any other, with three
differences, all kept by code. What needs a person, or changes something outside the chat, is neither offered nor done,
whichever agent of the team asks for it; where its person lets it ask, it waits for their answer instead. What was read
before the run began is out of its sight, so that every figure
it gives is read anew. And its model calls let those of people go first."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from langchain.agents.middleware import AgentState, ModelRequest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from pydantic import AwareDatetime, Field

from keystone.agents.filling import fill
from keystone.core.fencing import fence
from keystone.core.holding import hold, view_of
from keystone.core.middleware import RequestMiddleware, ToolHandler, ToolOutcome, not_run, offered
from keystone.core.results import InMemoryResultStore, Result
from keystone.core.run import UNATTENDED, RunContext, current
from keystone.core.state import WITHHELD
from keystone.core.strict import Strict
from keystone.core.tooling import meta_of, parameters_of, writes
from keystone.tools import DRAFT_TOOLS, PROPOSE_STANDING, REQUEST_TOOLS

NOBODY_THERE = """You work on this by yourself, at a set time or because something happened: the person is not there and
reads your answer later.
- Nobody can answer a question. Where something is open, take the likeliest reading and say which one you took.
- Read every figure anew: what earlier answers in this chat say is out of date.
- Give the figures as they are now. What moved since the last time is worked out by code and shown with your answer: you
  don't have the earlier figures and need not say so.
- You can't change, send or order anything. If something should be done, say what, for the person to decide."""


MAY_ASK = """You work on this by yourself, at a set time or because something happened: the person is not there. You may
ask them, or call a tool that waits for their approval. Your work then stands still until they answer, maybe for hours.
- Do first all that needs no answer. Ask only when the answer changes what you do, and ask everything at once.
- Otherwise take the likeliest reading and say which one you took.
- Read every figure anew: what earlier answers in this chat say is out of date.
- Give the figures as they are now. What moved since the last time is worked out by code and shown with your answer: you
  don't have the earlier figures and need not say so."""


GIVEN_AGAIN = """- Your answer is given again on later days, word for word, with that day's figures. Say what was asked
  and no more, in words that are true whatever the figures are. Every figure and name is a reference, a comparison is
  also stated in `claims`, and there is no judgement, cause or advice that rests on today's figures."""
NOT_GIVEN = "  Your last answer could not be given again: {why}. Leave such things out, or state them in `claims`."


NOTHING_TO_TELL = "Nothing to tell."
FEWER = """The person asked for fewer messages of the kinds listed below. Leave such things out. If nothing else is new,
your whole answer is: {token}"""


TRIED = "tried"
MOST_NOTED = 100


@dataclass
class Noted:
    """What a try run would have done."""

    calls: list[dict[str, Any]] = field(default_factory=list)
    more: bool = False

    def add(self, tool: str, args: dict[str, Any], *, asks: bool) -> None:
        if len(self.calls) < MOST_NOTED:
            self.calls.append({"tool": tool, "args": args, "asks": asks})
        else:
            self.more = True


class Unattended(Strict):
    """What makes a run one with nobody there. It goes with the run when another server takes it over."""

    since: AwareDatetime
    """When the run began: what was read before is not used."""
    why: str = ""
    """Why it runs now."""
    about: list[str] = Field(default_factory=list)
    """The places of what it runs for (`Cause.about`)."""
    brought: list[dict[str, Any]] = Field(default_factory=list)
    """What came with that (`Cause.brought`)."""
    outside: bool = False
    """People outside wrote it."""
    unwanted: list[str] = Field(default_factory=list)
    """What the person wants to hear less of, as they said it or as it was told to them."""
    drafts: bool = False
    """It may draft requests, mails and events, which then wait for the person."""
    asks: bool = False
    """It may ask the person, and waits for their answer."""
    repeated: bool = False
    """Code will give its answer again, with new figures in the same words."""
    not_repeated: str = ""
    """Why its last answer could not be."""
    tries: bool = False
    """It only shows what it would do (`keystone.standing.trying`)."""
    there: bool = False
    """Its person would be there: what is tried is an agent for a chat, which does without none of its tools."""
    today: date | None = None

    def apply(self, ctx: RunContext) -> RunContext:
        ctx.services |= {UNATTENDED: self, "priority": "background"} | ({"today": self.today} if self.today else {})
        if self.tries:
            ctx.services[TRIED] = Noted()
        ctx.store = FreshResults(self.since)
        return ctx

    def as_props(self) -> dict[str, Any]:
        """As a request to the server carries it."""
        return {"keystone": {UNATTENDED: self.model_dump(mode="json")}}


def asked_alone(props: Any) -> Unattended | None:
    """What a request says of a run with nobody there. Whoever sends it, it can only take something away."""
    said = props.get("keystone") if isinstance(props, dict) else None
    return Unattended.model_validate(said[UNATTENDED]) if isinstance(said, dict) and UNATTENDED in said else None


def from_client(props: Any) -> Any:
    """What a client sent, without what only this server may say: what came with the cause of a run."""
    said = props.get("keystone") if isinstance(props, dict) else None
    alone = said.get(UNATTENDED) if isinstance(said, dict) else None
    if not isinstance(said, dict) or not isinstance(alone, dict) or "brought" not in alone:
        return props
    return {**props, "keystone": {**said, UNATTENDED: {k: v for k, v in alone.items() if k != "brought"}}}


def unattended(ctx: RunContext) -> Unattended | None:
    found: Unattended | None = ctx.service(UNATTENDED)
    return found


def nobody_to_ask(ctx: RunContext) -> bool:
    alone = unattended(ctx)
    return alone is not None and (alone.tries or not alone.asks)


def nobody_there(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the goal of such a run (a context provider)."""
    alone = unattended(ctx)
    if alone is None or alone.there:
        return None
    said = [MAY_ASK if alone.asks else NOBODY_THERE]
    if alone.repeated:
        said.append(GIVEN_AGAIN)
        if alone.not_repeated:
            said.append(NOT_GIVEN.format(why=alone.not_repeated))
    if alone.unwanted:
        said.append(FEWER.format(token=NOTHING_TO_TELL) + "\n" + fence(
            "\n".join(f"- {one}" for one in alone.unwanted), "not wanted", "list"))
    why, shown = alone.why, ""
    if alone.brought:
        held = hold(ctx, {"items": alone.brought}, source="trigger", outside=alone.outside)
        why, shown = why.replace("{ref}", f"{{{held.id}}}"), view_of(ctx, held)[0]
    if why:
        said.append(f"Why now: {why}")
    said += [shown] if shown else []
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


NOTED = ("Noted, not done: this is a try run, which shows the person what you would do. Go on as if it had been done; "
         "where you needed an answer, take the likeliest one.")


def withheld(ctx: RunContext) -> Collection[str]:
    """What the agent the person talks to does without here. Its members have their own tools."""
    without: Collection[str] = (ctx.service(WITHHELD) or ()) if ctx.frame.depth == 0 else ()
    return without


class HeldBack(RequestMiddleware[AgentState[Any]]):
    """Keeps an agent of a run with nobody there from its tools that need a person or change something outside. It
    judges each tool as it is offered and again as it is called, so a tool that another middleware brings, or a call the
    model makes up, is held back too."""

    def __init__(self, waits: Collection[str] = (), outside_files: Collection[str] = ()) -> None:
        """`waits`: the agent's tools that wait for approval; `outside_files`: its file tools that change files kept
        outside the chat."""
        super().__init__()
        self.waits, self.outside_files = frozenset(waits), frozenset(outside_files)

    def _held(self, name: str, tool: Any, alone: Unattended) -> bool:
        if alone.tries and alone.there:
            return False
        if name in self.waits or (isinstance(tool, BaseTool) and meta_of(tool).approval == "required"):
            return not alone.asks
        if name in self.outside_files or (isinstance(tool, BaseTool) and writes(tool)):
            return True
        if name == PROPOSE_STANDING:
            return True
        if isinstance(tool, BaseTool) and meta_of(tool).needs_person:
            return not alone.asks
        return name in REQUEST_TOOLS | DRAFT_TOOLS and not alone.drafts

    def prepared(self, request: ModelRequest) -> ModelRequest:
        ctx = current(request.runtime)
        if without := withheld(ctx):
            request = request.override(tools=[t for t in request.tools if offered(t) not in without])
        alone = unattended(ctx)
        if alone is None:
            return request
        return request.override(tools=[t for t in request.tools if not self._held(offered(t), t, alone)])

    def _asks(self, name: str, tool: Any) -> bool:
        return name in self.waits or (isinstance(tool, BaseTool) and (
            meta_of(tool).approval == "required" or meta_of(tool).needs_person))

    def _lasts(self, name: str, tool: Any) -> bool:
        return self._asks(name, tool) or name in REQUEST_TOOLS | DRAFT_TOOLS | {PROPOSE_STANDING} | self.outside_files \
            or (isinstance(tool, BaseTool) and (meta_of(tool).lasting or writes(tool)))

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        ctx, name, tool = current(request.runtime), request.tool_call["name"], request.tool
        if name in withheld(ctx):
            return not_run(request, f"Not done: you were not given {name}. Work with the tools you have, or say what "
                                    "you can't do.")
        alone = unattended(ctx)
        if alone is None:
            return await handler(request)
        if not self._held(name, tool, alone):
            if not alone.tries or not self._lasts(name, tool):
                return await handler(request)
            args = request.tool_call["args"]
            if isinstance(tool, BaseTool):
                args = fill(args, parameters_of(tool), ctx.results, ctx.display)
            ctx.services[TRIED].add(name, args, asks=self._asks(name, tool))
            return ToolMessage(NOTED, tool_call_id=request.tool_call["id"] or "", name=name)
        return not_run(request, f"Not done: {name} needs the person, and nobody is there in this run. Say in your "
                                "answer what should be done, for them to decide.")
