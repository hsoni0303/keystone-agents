"""What a run keeps of its team's work when `together:` asks for it: each call of a member with what it was asked, how
it stands, and the conversation it can go on with."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage

from keystone.agents.notebook import Notebook
from keystone.core.run import RunContext
from keystone.core.specs import OrchestratorSpec
from keystone.core.state import FINAL, REMINDER_NAME, TURNS
from keystone.core.together import Together

TEAMWORK = "teamwork"
"""The service that holds the run's `TeamWork`."""
FOLLOW_UP = """{before}

{request}

What you read before is still held under the same ids: cite it as you did, and read only what is missing. Then submit \
a report on this request alone; your earlier report stands beside it."""
GOES_ON = "The agent that called you goes on from your report with this:"
STOPPED = "Your work ended before you could report ({error}). Go on with this:"


@dataclass
class Call:
    """One call of a member. `id` is its whole call id; `asked` has each request it got, the latest last."""

    id: str
    member: str
    kind: str = "worker"
    asked: list[str] = field(default_factory=list)
    status: str = "running"
    error: str | None = None
    follow_ups: int = 0
    """How often it was asked again in this question."""
    messages: list[AnyMessage] = field(default_factory=list)
    """Its conversation, for a follow-up in the same question."""
    turns: list[dict[str, Any]] = field(default_factory=list)
    """A record of each request it reported on, for a follow-up in a later question of the chat."""
    lead: RunContext | None = None
    """Who called it; None once the question is over."""
    rules: Together = field(default_factory=Together)
    working: bool = False
    """It has begun, and is not waiting for its turn, for the person, or over."""
    report: str | None = None
    """What it reported last, as its lead reads it."""
    announced: bool = False
    """Its lead asked for it in the same message as for others, and its own tool call has not come to it yet."""
    turn: asyncio.Lock = field(default_factory=asyncio.Lock)
    """Its requests are worked on one after the other."""

    @property
    def reads_notes(self) -> bool:
        """Whether it is an agent of ours: a graph of its own and an agent elsewhere have no place for a note."""
        return self.kind in ("worker", "orchestrator")

    def given(self, brief: str, asked: str) -> dict[str, Any]:
        """The state its graph begins with. A member that has its messages is sent only what is new: that is no question
        of its own, so its prompt stays the same up to there and the model server need not read it again."""
        if not self.messages:
            return {"messages": [HumanMessage(brief)], **({TURNS: self.turns} if self.turns else {})}
        before = GOES_ON if self.error is None else STOPPED.format(error=self.error)
        return {"messages": [*self.messages, HumanMessage(FOLLOW_UP.format(before=before, request=asked),
                                                          name=REMINDER_NAME)]}

    def keep(self, state: Mapping[str, Any]) -> None:
        """Keep the conversation as its graph left it, as far as it is whole."""
        self.messages = _whole(list(state.get("messages") or self.messages))
        records = state.get(TURNS) or []
        if state.get(FINAL) and records:
            n = len(self.turns) + 1
            self.turns = [*self.turns, {**records[-1], "n": n, "id": f"{self.id}-{n}", "question": self.asked[-1]}]


def _whole(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Without a last reply whose tool calls were never answered: no model takes a conversation with one."""
    while messages and isinstance(messages[-1], AIMessage) and messages[-1].tool_calls:
        messages.pop()
    return messages


@dataclass
class TeamWork:
    """The calls of the whole run, nested teams' included, by their whole call id."""

    calls: dict[str, Call] = field(default_factory=dict)
    book: Notebook = field(default_factory=Notebook)
    loaded: bool = False
    """What the chat kept of earlier questions, or of this one in another process, has been taken in."""

    def announce(self, ctx: RunContext, parent: OrchestratorSpec, call_id: str, member: str, need: str) -> None:
        """A call its lead made in one message with others, so that whichever begins first knows of the rest."""
        rules, full = rules_of(parent, ctx), ctx.frame.under(call_id)
        if rules is not None and full not in self.calls:
            self.calls[full] = Call(full, member, asked=[need], lead=ctx, rules=rules, announced=True)

    def begins(self, ctx: RunContext, parent: OrchestratorSpec, child: RunContext, need: str) -> Call | None:
        """A member begins to work on `need`: a new call, or one that goes on. None: its lead keeps nothing."""
        rules = rules_of(parent, ctx)
        if rules is None:
            return None
        call = self.calls.setdefault(child.frame.call_id, Call(
            child.frame.call_id, child.frame.agent, child.frame.kind))
        if call.announced or call.status == "waiting":  # the same request: as announced, or gone on with after a wait
            call.asked.pop()
        call.kind, call.announced = child.frame.kind, False
        call.asked.append(need)
        call.lead, call.rules, call.status = ctx, rules, "running"
        return call

    def ends(self, call: Call, outcome: Any) -> None:
        """It works no more: it reported (a `CallOutcome`), broke off, or waits for the person."""
        call.working, call.status, call.error = False, outcome.status, outcome.error
        outcome.unanswered = [{"asked": note.named, "question": note.text} for note in
                              self.book.open_questions(call.id)]
        if outcome.status == "done":
            call.report = outcome.content()

    def of(self, ctx: RunContext) -> Call | None:
        """The call this context works in."""
        return self.calls.get(ctx.frame.call_id)

    def under(self, ctx: RunContext) -> dict[str, Call]:
        """The calls `ctx`'s agent made, by the id it knows them under."""
        head = ctx.frame.under()
        return {short: call for full, call in self.calls.items()
                if full.startswith(head) and "." not in (short := full[len(head):])}


def rules_of(parent: OrchestratorSpec, ctx: RunContext) -> Together | None:
    """How this lead's team works together; None: it doesn't, or that is switched off."""
    return parent.together if ctx.features.merged(parent.features).together else None


def teamwork(ctx: RunContext) -> TeamWork:
    work: TeamWork = ctx.services.setdefault(TEAMWORK, TeamWork())
    return work
