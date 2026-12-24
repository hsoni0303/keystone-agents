"""A question that stops the run until the person answers it (a LangGraph interrupt). A tool that asks one runs again
from its start when the answer comes, so what it does before must be the same each time."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from langgraph.config import get_config
from langgraph.types import interrupt

from keystone.core.run import RunContext
from keystone.core.words import phrase

YES = phrase("yes, y, ok, okay, sure")
"""What a person may write for yes. A project's own words for it count besides these."""
YES_SAID, NO_SAID = phrase("Yes"), phrase("No")
GO_ON, DONT = phrase("Go on"), phrase("Don't")
"""The options where the person is asked about something large before it begins."""
TOLD = "_told_questions"
"""The service with the questions of this run that the person's app was told."""


def answer_text(answer: Any) -> str:
    if isinstance(answer, dict):
        return str(answer.get("answer") or answer.get("text") or json.dumps(answer, ensure_ascii=False))
    return str(answer)


def asked(ctx: RunContext, question: str, options: Sequence[str] = (), assumption: str | None = None,
          about: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The question as the person's app is told it: once, however often the tool that asks starts again. `about`: more
    for the app to show with it."""
    payload = {"question": question, "options": list(options), "assumption": assumption,
               "call_id": ctx.frame.call_id or None, "agent": ctx.frame.agent, **(about or {})}
    told: list[str] = ctx.services.setdefault(TOLD, [])
    this = f"{_step()} {question}"
    if this not in told:
        told.append(this)
        ctx.emit("question.asked", **payload)
    return payload


def _step() -> str:
    """The tool call that asks, by the name LangGraph has for its step; it keeps it when the run goes on."""
    try:
        return str(get_config()["configurable"].get("checkpoint_ns") or uuid.uuid4())
    except RuntimeError:  # outside a graph nothing starts again
        return str(uuid.uuid4())


def for_themselves(payload: dict[str, Any]) -> dict[str, Any]:
    """The question marked as one the person must answer in their own app: an agent that asks for them may not."""
    return {**payload, "themselves": True}


def wait_for(payload: dict[str, Any]) -> str:
    return answer_text(interrupt(payload))


def agreed(ctx: RunContext, question: str, yes: str, no: str, *, themselves: bool = False,
           about: Mapping[str, Any] | None = None) -> tuple[bool, str]:
    """Whether the person says yes, and what they said. `yes` and `no` are phrases, shown in the project's own words;
    who picks one said it in ours. `themselves`: see `for_themselves`; `about`: see `asked`."""
    own = {ctx.display.say(text): text for text in (yes, no)}
    payload = asked(ctx, question, list(own), about=about)
    said = wait_for(for_themselves(payload) if themselves else payload).strip()
    said = next((text for shown, text in own.items() if said.casefold() == shown.casefold()), said)
    first = said.split(maxsplit=1)[0].strip(",.!").casefold() if said else ""
    return said.casefold() == yes.casefold() or first in _yes(ctx), said


def _yes(ctx: RunContext) -> set[str]:
    return {word.strip().casefold() for text in (YES, ctx.display.say(YES)) for word in text.split(",")}


def actions_of(waits: Any) -> list[dict[str, Any]]:
    """The actions a run waits to have approved, by what its interrupt holds; none where it waits for an answer."""
    return list(waits.get("action_requests") or []) if isinstance(waits, dict) else []
