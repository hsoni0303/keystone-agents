"""Per-question material (glossary hits, the recall index, anything a provider adds) goes after the person's
question, never into the system prompt. It is computed once when the question arrives and placed identically on
every model call of the run."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, NotRequired

from langchain.agents.middleware import AgentState, ModelRequest
from langchain_core.messages import AnyMessage, HumanMessage

from keystone.context.glossary import GlossarySearch, describe
from keystone.core.clock import now, own_zone, today
from keystone.core.middleware import RequestMiddleware
from keystone.core.run import RunContext, current
from keystone.core.state import AFTER_QUESTION, CARRIED, REMINDER_NAME, question_at, read

Provider = Callable[[RunContext, str, dict[str, Any]], str | None]
"""(run context, the question, graph state) -> text to add after the question, or None."""


class AfterQuestionState(AgentState[Any]):
    keystone_after_question: NotRequired[str | None]


def glossary_provider(index: GlossarySearch, top_k: int) -> Provider:
    def provide(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        hits = index.search(question, top_k)
        return "Terms in this question:\n" + "\n".join(map(describe, hits)) if hits else None

    return provide


def the_day(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """The day, and the time on the person's own clock. Said with each question, not in the system prompt: agents are
    built once and outlive the day."""
    day, theirs = today(ctx), now(ctx)
    other = "" if theirs.date() == day else f" on {theirs:%A, %d %B}"
    return (f"Today is {day:%A, %d %B %Y}. When this was asked it was {theirs:%H:%M}{other} for the person, in the "
            f"time zone {own_zone(ctx).key} (UTC{theirs:%:z}).")


def earlier_questions(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """The index of the chat's earlier questions, as `EarlierTurns` chose it when this one arrived."""
    return (state.get(CARRIED) or {}).get("index")


def place(messages: Sequence[AnyMessage], text: str | None) -> list[AnyMessage]:
    """`text` placed right after the last message the person wrote."""
    if not text:
        return list(messages)
    last = question_at(messages)
    note = HumanMessage(content=text, name=REMINDER_NAME, id="keystone-after-question")
    return [*messages[: last + 1], note, *messages[last + 1 :]]


class AfterQuestion(RequestMiddleware[AfterQuestionState]):
    state_schema = AfterQuestionState

    def __init__(self, providers: Sequence[Provider]) -> None:
        super().__init__()
        self.providers = list(providers)

    def before_agent(self, state: AfterQuestionState, runtime: Any) -> dict[str, Any] | None:
        asked = question_at(state["messages"])
        if asked < 0 or not self.providers:
            return {AFTER_QUESTION: None}
        question = str(state["messages"][asked].text)
        ctx = current(runtime)
        parts = [text for provide in self.providers if (text := provide(ctx, question, dict(state)))]
        return {AFTER_QUESTION: "\n\n".join(parts) or None}

    def prepared(self, request: ModelRequest) -> ModelRequest:
        return request.override(messages=place(request.messages, read(request.state, AFTER_QUESTION)))
