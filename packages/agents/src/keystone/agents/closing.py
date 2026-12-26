"""How a research comes to its end (`research.then`, `research.seconds`). With the findings before it a model likes to
look everything up once more, and its answer never comes. So code says which tools are left, and when time is up."""

from __future__ import annotations

import time
from collections.abc import Sequence

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from keystone.agents.answer_now import ALLOWED
from keystone.core.holding import was_refused
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec
from keystone.core.state import LAST_TO_FINISH, question_at

RESEARCH = "research"
UNTIL = "_research_until"
"""The service that says when a research must be over (`time.monotonic`)."""
LOOKING = 3 / 4
"""The share of `seconds` that may go into looking: the rest is for the answer."""
ENOUGH = ("The research is done: write the answer now from what it found. Only tools that finish or work with what is "
          "held are left to you.")
TOO_LONG = ("The time for this research is up: hand in the answer now, from what was found. What you hand in goes out, "
            "so leave out what you can't show, and say what stayed open.")


def begun(ctx: RunContext, seconds: float | None) -> float | None:
    """When the looking must stop; the answer has a little longer."""
    if seconds is None:
        return None
    now = time.monotonic()
    ctx.services[UNTIL] = now + seconds
    return now + seconds * LOOKING


def over(spec: AgentSpec, ctx: RunContext, messages: Sequence[BaseMessage]) -> tuple[str, int] | None:
    """What the agent is told when its research has to end, and how many of its last calls that leaves it."""
    until: float | None = ctx.service(UNTIL)
    if until is not None and time.monotonic() >= until:
        return TOO_LONG, LAST_TO_FINISH - 1
    since = _since(spec, messages)
    if since and any(call["name"] not in ALLOWED for m in since if isinstance(m, AIMessage) for call in m.tool_calls):
        return ENOUGH, 1
    return None


def left(spec: AgentSpec, messages: Sequence[BaseMessage]) -> frozenset[str] | None:
    """The tools an agent may use now that it has the findings; None: as many as ever."""
    if spec.research is None or _since(spec, messages) is None:
        return None
    return ALLOWED | set(spec.research.then or ())


def findings_at(messages: Sequence[BaseMessage]) -> int | None:
    """Where the findings of this question's research stand, if it had one."""
    return next((i for i in range(len(messages) - 1, question_at(messages), -1)
                 if isinstance(m := messages[i], ToolMessage) and m.name == RESEARCH and not was_refused(m)), None)


def _since(spec: AgentSpec, messages: Sequence[BaseMessage]) -> Sequence[BaseMessage] | None:
    """What came after the findings of this question's research, where its end is bounded."""
    if spec.research is None or spec.research.then is None:
        return None
    ended = findings_at(messages)
    return None if ended is None else messages[ended + 1:]
