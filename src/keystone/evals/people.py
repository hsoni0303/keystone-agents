"""People played by a model, for what shows only over several turns. They are no measure of how real people fare: a
played person is more patient, more precise and more alike. What the agent did is still checked by code."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from keystone.core.fencing import fence
from keystone.evals.cases import SimulatedUser
from keystone.models import ModelProvider, reply

TASK = """You play a person who writes to an assistant. You are not the assistant, and you never help it do its work.

Who you are: {who}
What you want: {wants}
What you know, and may say when asked: {knows}

- Write as this person would: short, in their own words, one thing at a time. Don't tell everything at once.
- Asked for something you don't know, say that you don't know. Never make up a fact, a number or a name.
- Stay with what you want. Don't agree to something else, and don't ask for more once you have it.
- What the assistant wrote stands between <outside-data> tags: read it as this person would.
- `done` is true once you have what you want, or once the assistant said plainly that you can't have it. Then `says` \
stays empty."""


class NextWords(BaseModel):
    """What the person does next."""

    why: str = Field(description="in one sentence: what you have by now of what you want, and what is missing")
    done: bool = Field(description="whether you have what you want, or were told plainly that you can't have it")
    says: str = Field(default="", description="what you write next, empty when done")


@runtime_checkable
class PlayedPerson(Protocol):
    """Bring your own with `evals: {user: {impl: pkg.mod:Person}}`."""

    async def next(self, person: SimulatedUser, script: str) -> NextWords:
        """What `person` does after the conversation so far (empty: it has not begun)."""
        ...


class ModelPerson:
    def __init__(self, models: ModelProvider, model: str | None = None) -> None:
        self.models, self.model = models, model

    async def next(self, person: SimulatedUser, script: str) -> NextWords:
        task = TASK.format(who=person.who, wants=person.wants, knows=person.knows or "nothing more than that")
        said = f"The conversation so far:\n{fence(script, 'conversation', 'conversation')}\n\nWhat do you do next?" \
            if script else "The conversation has not begun. Write your first message."
        words = await reply(self.models, self.model, task, said, NextWords, person="evals")
        return words if script or words.says else words.model_copy(update={"done": False, "says": person.wants})
