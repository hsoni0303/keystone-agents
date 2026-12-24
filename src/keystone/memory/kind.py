"""A kind of memory: what it keeps of a person when a question was answered, what it says when the next one comes, the
tools an agent has for it, and how the person sees and changes it. `Meanings`, `Profile` and `PastChats` are keystone's;
one of your own is a class with the methods it needs, named under `memory.kinds`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from keystone.core.errors import KeystoneError, NotFoundError
from keystone.core.pack import Term
from keystone.core.principal import Principal
from keystone.core.run import RunContext
from keystone.memory.shelf import Shelf, Value

if TYPE_CHECKING:
    from keystone.memory.memory import Memory


class MemoryRefused(KeystoneError):
    """Something that can't be remembered, and why."""

    code = "memory.refused"


@dataclass(frozen=True)
class Answered:
    """A question of the person's and the answer they read."""

    thread: str
    n: int
    """Its number in the chat, from 1."""
    question: str
    answer: str
    at: datetime
    outside: bool = False
    """The answer shows text from outside (a web page): it is fenced wherever a model reads it again."""
    by_agent: bool = False
    """An agent asked it, in a thread it opened: it says nothing of the person."""


class Item(BaseModel):
    """One remembered thing, as its person sees it."""

    id: str
    kind: str
    title: str
    text: str = ""
    part: str | None = None
    at: str
    changed_at: str | None = None
    chat: str | None = None
    """The chat it came from."""
    source: str = "person"
    """Who put it there: the `person`, or `learned` from their questions."""
    editable: list[str] = Field(default_factory=list)


class Edit(BaseModel):
    """One line that changes: `before` is None for a new one, `after` for one that goes."""

    id: str | None = None
    part: str | None = None
    before: str | None = None
    after: str | None = None
    why: str = ""


class Change(BaseModel):
    """What the person's words, or tidying, would change, to be looked at first."""

    id: str
    edits: list[Edit] = Field(default_factory=list)
    done: bool = False


class MemoryKind:
    """What a kind can do. Each method does nothing until a kind says otherwise."""

    name: str = ""
    label: str = ""
    adds: bool = False
    """The person can write one of their own."""
    told: bool = False
    """The person can say in their own words what should change (`propose`)."""
    tidies: bool = False
    """It can say how it would get shorter (`tidy`)."""
    parts: Mapping[str, str] = {}
    """The parts its items are in (`Item.part`), each with its name as people read it."""
    memory: Memory
    """What it belongs to: the models, the pack, the person's switches. Set when the kind is added."""

    def tools(self, *, can_ask: bool) -> Sequence[BaseTool]:
        """For an agent that has this kind. `can_ask`: it can stop to ask the person."""
        return ()

    async def load(self, shelf: Shelf) -> Any:
        """Read once when a question comes; `say` and `terms` get what it returns."""
        return None

    def say(self, loaded: Any, question: str) -> str | None:
        """What stands after the person's question."""
        return None

    def terms(self, loaded: Any) -> list[Term]:
        """Words the person gave a meaning: `define` and `find_measure` read them first."""
        return []

    async def keep(self, shelf: Shelf, answered: Sequence[Answered], ctx: RunContext) -> None:
        """Questions answered since the last time, once each. It runs beside the answer, never in its way."""

    async def items(self, shelf: Shelf) -> list[Item]:
        return []

    async def add(self, shelf: Shelf, values: Mapping[str, Any]) -> Item:
        raise MemoryRefused(f"nothing can be added to {self.label or self.name}")

    async def change(self, shelf: Shelf, id: str, values: Mapping[str, Any]) -> Item:
        raise MemoryRefused(f"{self.label or self.name} can only be deleted")

    async def propose(self, shelf: Shelf, words: str, person: Principal) -> Change:
        """What these words of the person would change. Nothing does until `apply`."""
        raise MemoryRefused(f"{self.label or self.name} is not changed by telling it")

    async def tidy(self, shelf: Shelf, person: Principal) -> Change:
        """What would make it shorter and lose nothing that holds. Nothing does until `apply`."""
        raise MemoryRefused(f"{self.label or self.name} has nothing to tidy")

    async def apply(self, shelf: Shelf, id: str) -> Change:
        raise NotFoundError("there is no such change")

    async def undo(self, shelf: Shelf, id: str) -> Change:
        raise NotFoundError("there is no such change")

    async def drop(self, shelf: Shelf, id: str) -> None:
        await self.one(shelf, id)
        await shelf.drop(id)

    @staticmethod
    async def one(shelf: Shelf, id: str) -> Value:
        """What is kept under it; an error when nothing is."""
        found = await shelf.get(id)
        if found is None:
            raise NotFoundError(f"nothing is remembered as '{id}'")
        return found

    async def clear(self, shelf: Shelf) -> None:
        await shelf.clear()

    async def forget_chat(self, shelf: Shelf, thread: str) -> None:
        """The chat was deleted."""
        await shelf.clear(thread=thread)
