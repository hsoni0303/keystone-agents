"""What an eval sees of a chat: each question with what came back, and every step on the way. Checks read only this, so
they work alike on a project in this process, on a running server, and on an agent that isn't keystone's."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any, Literal

from pydantic import BaseModel, Field


class Step(BaseModel):
    """One thing an agent did: a call to its model, to a tool, or to a member of its team."""

    kind: Literal["model", "tool", "member"]
    name: str
    agent: str = ""
    args: dict[str, Any] = Field(default_factory=dict)
    ran: bool = True
    """False: the model called the tool, and it was stopped before it ran (it waits for a yes, or was refused)."""
    failed: bool = False
    lost: bool = False
    """The model's server didn't answer this call."""
    given: bool = False
    """The case gave the result; the tool itself did not run."""
    returned: str = ""
    """The start of what the tool answered, as the agent read it."""
    id: str = ""
    start: float = 0.0
    """Seconds since the question was asked."""
    seconds: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0


def asked_member(asker: str | None, under: str | None, told: Mapping[str, Any], start: float) -> Step:
    """A member that was asked, by what the event of it told. The call's id is local to who asked: the same member may
    be asked by two agents, each `under` a call of its own, and a call may be asked again."""
    return Step(kind="member", name=str(told["member"]), agent=asker or "", start=start,
                id=f"{under or ''}/{told['call_id']}/{told.get('round', 1)}", args={"need": told.get("need", "")})


class Cited(BaseModel):
    """A figure of an answer that code filled in from what a tool returned."""

    ref: str
    value: Any = None
    unit: str | None = None
    in_table: bool = False
    """It stands in a table of the answer, not in its words."""


class Approval(BaseModel):
    """An action the agent wanted to do, and what the person of the case said to it."""

    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    given: bool = False


class Turn(BaseModel):
    """One question, with all that happened until its answer."""

    asked: str = ""
    text: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    figures: list[Cited] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    asked_back: list[str] = Field(default_factory=list)
    """What the agent asked the person before it answered."""
    approvals: list[Approval] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    seconds: float = 0.0
    offered: list[str] = Field(default_factory=list)
    """Every tool that a model was offered on the way."""
    waiting: dict[str, Any] = Field(default_factory=dict)
    """What the run still waits for the person to say, by id."""

    @property
    def words(self) -> str:
        """The answer without its tables: what it says, not what it lays out beside it."""
        return "\n".join(line for line in self.text.splitlines() if not line.lstrip().startswith("|"))

    @property
    def tables(self) -> list[list[dict[str, Any]]]:
        """The rows of each table, as the reader sees them."""
        return [list(t.get("rows") or []) for t in self.data.get("tables") or []]

    def then(self, later: Turn) -> Turn:
        """This turn, gone on with after the person said something."""
        steps = {s.id or f"{i}": s for i, s in enumerate(self.steps)}
        for i, step in enumerate(later.steps, len(self.steps)):
            before = steps.get(step.id) if step.id else None
            agent = step.agent or (before.agent if before is not None else "")
            moved = step.model_copy(update={"start": step.start + self.seconds, "agent": agent})
            steps[step.id or f"{i}"] = moved if before is None or not before.ran else before.model_copy(
                update={"seconds": moved.start + moved.seconds - before.start, "failed": step.failed,
                        "returned": step.returned})
        return later.model_copy(update={
            "asked": self.asked, "asked_back": self.asked_back + later.asked_back,
            "approvals": self.approvals + later.approvals, "steps": list(steps.values()),
            "offered": sorted({*self.offered, *later.offered}),
            "seconds": self.seconds + later.seconds})


class Conversation(BaseModel):
    turns: list[Turn] = Field(default_factory=list)
    satisfied: bool | None = None
    """With a simulated user: whether they said they have what they came for."""

    @property
    def steps(self) -> list[Step]:
        return [s for t in self.turns for s in t.steps]

    @property
    def seconds(self) -> float:
        return sum(t.seconds for t in self.turns)

    @property
    def tokens(self) -> int:
        return sum(s.tokens_in + s.tokens_out for s in self.steps)

    def of(self, kind: str) -> list[Step]:
        return [s for s in self.steps if s.kind == kind]

    def script(self) -> str:
        """The chat as it reads: who said what."""
        def lines() -> Iterator[str]:
            for turn in self.turns:
                yield f"Person: {turn.asked}"
                yield from (f"Agent asks: {q}" for q in turn.asked_back)
                if turn.text:
                    yield f"Agent: {turn.text}"
        return "\n\n".join(lines())

    def messages(self) -> list[dict[str, Any]]:
        """The chat with its tool calls in the form of OpenAI's chat messages, which other evaluators read."""
        out: list[dict[str, Any]] = []
        for turn in self.turns:
            out.append({"role": "user", "content": turn.asked})
            out += [{"role": "assistant", "content": "", "tool_calls": [
                {"id": s.id, "type": "function", "function": {"name": s.name, "arguments": json.dumps(s.args)}}]}
                for s in turn.steps if s.kind == "tool"]
            out.append({"role": "assistant", "content": turn.text})
        return out
