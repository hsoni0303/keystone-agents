"""A question that stops the run until the person answers it (a LangGraph interrupt). A tool that asks one runs again
from its start when the answer comes, so what it does before must be the same each time."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from langgraph.config import get_config
from langgraph.types import interrupt

from keystone.core.errors import KeystoneError
from keystone.core.run import RunContext
from keystone.core.words import phrase

YES = phrase("yes, y, ok, okay, sure")
"""What a person may write for yes. A project's own words for it count besides these."""
YES_SAID, NO_SAID = phrase("Yes"), phrase("No")
_NO = ("no", "n", "no thanks", "no thank you", "don't", "not now", "nope")
GO_ON, DONT = phrase("Go on"), phrase("Don't")
"""The options where the person is asked about something large before it begins."""
ASKS_NOW = "_asks_now"
"""The service with the step in which an agent asks for a yes, and the tool call that does."""
TOLD = "_told_questions"
"""The service with the questions of this run that the person's app was told."""


class OneQuestionError(KeystoneError):
    """The person is asked one thing at a time."""

    code = "question.open"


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
    this = f"{this_step()} {question}"
    if this not in told:
        told.append(this)
        ctx.emit("question.asked", **payload)
    return payload


def _one_yes(ctx: RunContext) -> None:
    """Of two tools that an agent calls together, one asks for a yes: a person who says it to the one they see would
    have the other still before them, and the chat stands still."""
    try:
        now = ctx.frame.call_id, (get_config().get("metadata") or {}).get("langgraph_step")
    except RuntimeError:  # outside a graph nothing runs beside it
        return
    asks: tuple[Any, str] | None = ctx.service(ASKS_NOW)
    if asks is not None and asks[0] == now and asks[1] != this_step():
        raise OneQuestionError("another question to the person is open", fix="do this once they have answered it")
    ctx.services[ASKS_NOW] = now, this_step()


def this_step() -> str:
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
    _one_yes(ctx)
    own = {ctx.display.say(text): text for text in (yes, no)}
    payload = asked(ctx, question, list(own), about=about)
    said = wait_for(for_themselves(payload) if themselves else payload).strip()
    ctx.services.pop(ASKS_NOW, None)
    said = next((text for shown, text in own.items() if said.casefold() == shown.casefold()), said)
    first = said.split(maxsplit=1)[0].strip(",.!").casefold() if said else ""
    return said.casefold() == yes.casefold() or first in _yes(ctx), said


def without_yes(said: str, no: str) -> str:
    """What an agent is told of an answer that is no yes. A person who wrote something else than the `no` they were
    offered may have asked something new: that is not lost, and no plain refusal either."""
    if not said or said.casefold().strip(" .!") in {no.casefold(), *_NO}:
        return f"The person answered: {said or no}."
    return (f"The person did not say yes. They wrote this instead, and it is their newest message, to be answered "
            f"now: {said}")


def _yes(ctx: RunContext) -> set[str]:
    return {word.strip().casefold() for text in (YES, ctx.display.say(YES)) for word in text.split(",")}


def actions_of(waits: Any) -> list[dict[str, Any]]:
    """The actions a run waits to have approved, by what its interrupt holds; none where it waits for an answer."""
    return list(waits.get("action_requests") or []) if isinstance(waits, dict) else []
