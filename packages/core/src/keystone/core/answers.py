"""An answer as it is kept to be looked at later, and what was said of it: by its person, or by a judge."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from keystone.core.errors import KeystoneError
from keystone.core.principal import public_thread
from keystone.core.results import utcnow

RATING = "rating"
"""The score a person gives: 1 for a thumb up, 0 for one down."""
PROBLEM = "problem"
"""The score of an answer its person reported."""


ANSWER = "-answer"


def answer_id(question: str) -> str:
    """The id an answer's message has, by that of its question or run."""
    return f"{question}{ANSWER}"


def question_id(answer: str) -> str:
    """The other way round; an id of a question stays."""
    return answer.removesuffix(ANSWER)


class FeedbackError(KeystoneError):
    code = "feedback.refused"


class AnswerRecord(BaseModel):
    """One finished run: what was asked, what came of it, and how it was worked on."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    owner: str
    workspace: str = "default"
    thread: str
    """The chat as it is stored."""
    agent: str
    names: list[str] = Field(default_factory=list)
    """What clients call the answer: the ids its message had while it was streamed and has in the chat."""
    support: str = ""
    """A short code for the person to pass on, and for who helps them to find the answer by."""
    question: str = ""
    text: str = ""
    outcome: str = "ok"
    error: str | None = None
    """The code of the error its person was given."""
    flags: list[str] = Field(default_factory=list)
    sent_back: list[str] = Field(default_factory=list)
    """The checks that refused a draft of it before it went out."""
    evidence: str = ""
    """What the agents read for it, for a judge."""
    steps: list[dict[str, Any]] = Field(default_factory=list)
    """Each model call, tool call and check: {kind, name, agent, outcome, ms}."""
    tokens: dict[str, int] = Field(default_factory=dict)
    cost: float | None = None
    """What its model calls cost; None: their models have no price."""
    seconds: float = 0
    trace_id: str = ""
    incognito: bool = False
    """Its chat was: then neither the question, the answer nor what was read is kept here."""
    due: list[str] = Field(default_factory=list)
    """The rules that still have to grade it."""
    created_at: datetime = Field(default_factory=utcnow)


class Score(BaseModel):
    """What somebody, or something, thinks of an answer. An answer has one score of a name; a new one replaces it."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    name: str
    value: float
    good: bool
    comment: str = ""
    reasons: list[str] = Field(default_factory=list)
    source: Literal["person", "judge"] = "person"
    by: str | None = None
    """The model that judged."""
    withdrawn: bool = False
    """It was taken back: nobody is shown it, and who was told of it is still to be told so."""
    at: datetime = Field(default_factory=utcnow)
    """When the first score of this name was given."""
    changed_at: datetime = Field(default_factory=utcnow)


def said(score: Score) -> dict[str, Any]:
    """A score as anybody sees it who may."""
    return score.model_dump(mode="json", exclude={"run_id", "withdrawn", "changed_at"})


def wrong_with(answer: AnswerRecord, scores: Sequence[Score]) -> list[str]:
    """What speaks against an answer, in few words of our own or its person's, so that alike ones can be counted."""
    found = [answer.error or "failed"] if answer.outcome == "failed" else []
    found += ["a check's warning"] if answer.flags else []
    found += [f"sent back: {check}" for check in answer.sent_back]
    for score in (s for s in scores if not s.good):
        plain = {RATING: "rated down", PROBLEM: "reported"}.get(score.name, score.name)
        found += [f"judge: {score.name}"] if score.source == "judge" else score.reasons or [plain]
    return list(dict.fromkeys(found))


def for_review(answer: AnswerRecord, scores: Sequence[Score]) -> dict[str, Any]:
    """An answer for who looks after the app: what was asked and answered, not who asked."""
    kept = answer.model_dump(mode="json", include={
        "run_id", "agent", "question", "text", "outcome", "error", "flags", "sent_back", "tokens", "cost", "seconds",
        "trace_id", "created_at"})
    return kept | {"code": answer.support, "thread_id": public_thread(answer.thread),
                   "wrong": wrong_with(answer, scores), "scores": [said(s) for s in scores]}
