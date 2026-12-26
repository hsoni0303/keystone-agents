"""Who writes the lessons: a model that is shown what went wrong. It sees only cases of the `train` split, under names
that tell nothing, and is never told that others exist."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from keystone.core.fencing import FENCE_RULE, fence
from keystone.models import ModelProvider, reply

TASK = f"""You help an agent to do better. It answers people's questions with tools. You are shown its text, its \
tools, and questions of its test set that it got wrong: what it did, what its tools answered, what it said, and what \
was wrong with that.

Find ONE mistake that several of the questions share, and write ONE lesson that prevents it: one or two sentences \
on HOW to work. Say which tool or field to use, what it really holds, how to work something out, or what a word \
means here. Give a rule's own number in digits ("15 minutes"), if it has one. Stay under 300 characters: many \
lessons are read before every answer. A number that stands in a lesson is known to the agent's tools from then on, \
even when one refused it before, so never tell it to work something out without them.

A lesson must hold for every question of its kind, not only for those you see. So never write a figure that is an \
answer, a date, an address, the name of a record, a person or a place, nor words copied from what a tool answered, \
nor the id of a result such as `p1`, which means something else in every chat.

When a lesson the agent has is wrong or was not enough, name its number in `instead_of` and write a better one. \
Leave `lesson` empty when you can't explain any of the mistakes.

{FENCE_RULE}"""


class Failure(BaseModel):
    """A question an agent got wrong."""

    case: str
    asked: str
    did: list[str] = Field(default_factory=list)
    """Its calls, each with the start of what came back."""
    said: str = ""
    wrong: list[str] = Field(default_factory=list)


class Trouble(BaseModel):
    """All that is told to whoever writes lessons."""

    text: str
    """The agent's own text."""
    tools: dict[str, str] = Field(default_factory=dict)
    lessons: list[str] = Field(default_factory=list)
    """Those it has."""
    failures: list[Failure]
    tried: list[str] = Field(default_factory=list)
    """Lessons that did not help, or could not be taken, with the reason."""


class Proposal(BaseModel):
    """A lesson for an agent."""

    mistake: str = Field(description="what goes wrong, in a few words")
    lesson: str = Field(description="one or two sentences on how to work")
    instead_of: int | None = Field(default=None, description="the number of an earlier lesson that this one replaces")


@runtime_checkable
class Writer(Protocol):
    """Bring your own with `improve: {writer: {impl: pkg.mod:Writer}}`."""

    async def propose(self, trouble: Trouble) -> Proposal | None:
        """One lesson; None when nothing can be learned from it."""
        ...


class ModelWriter:
    def __init__(self, models: ModelProvider, model: str | None = None, task: str = TASK) -> None:
        self.models, self.model, self.task = models, model, task

    async def propose(self, trouble: Trouble) -> Proposal | None:
        said = await reply(self.models, self.model, self.task, _told(trouble), Proposal, person="improve",
                           priority="background")
        return said if said.lesson.strip() else None


def _told(trouble: Trouble) -> str:
    parts = [f"The agent's text:\n{trouble.text or '(none)'}",
             "Its tools:\n" + "\n".join(f"- {name}: {about}" for name, about in trouble.tools.items())]
    if trouble.lessons:
        parts.append("Lessons it has:\n" + "\n".join(f"{n}. {text}" for n, text in enumerate(trouble.lessons, 1)))
    if trouble.tried:
        parts.append("Tried before, without success:\n" + "\n".join(f"- {text}" for text in trouble.tried))
    parts.append(fence("\n\n".join(map(_failure, trouble.failures)), "test questions", "questions"))
    return "\n\n".join(parts)


def _failure(one: Failure) -> str:
    lines = [f"[{one.case}] {one.asked}", *(f"  it did: {did}" for did in one.did), f"  it said: {one.said}",
             *(f"  wrong: {wrong}" for wrong in one.wrong)]
    return "\n".join(lines)
