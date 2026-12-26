"""What takes the place of what, and what is never remembered of a person."""

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError

from keystone.core.principal import Principal
from keystone.memory import Memory, profile
from keystone.memory.config import MemoryConfig
from keystone.memory.kind import MemoryRefused
from keystone.memory.shelf import Shelf

ANA = Principal(user_id="ana")


def remembering(**config: Any) -> Memory:
    store = InMemoryStore()

    async def turns(_: str) -> list[Any]:
        return []

    return Memory(MemoryConfig(**config), SimpleNamespace(), store=lambda: store, turns=turns)  # type: ignore[arg-type]


async def lines(kind: Any, shelf: Shelf) -> set[str]:
    return {item.title for item in await kind.items(shelf)}


@pytest.mark.parametrize(("answer", "left"), [
    (0, {"Wants long answers"}), (None, {"Wants short answers", "Wants long answers"}),
    (7, {"Wants short answers", "Wants long answers"}), ("late", {"Wants short answers", "Wants long answers"}),
    ("broken", {"Wants short answers", "Wants long answers"})])
async def test_a_changed_wish_takes_the_place_of_the_old_one(monkeypatch: pytest.MonkeyPatch, answer: Any,
                                                             left: set[str]) -> None:
    async def asked(*_: Any) -> Any:
        if answer == "late":
            await asyncio.sleep(5)
        if answer == "broken":
            raise RuntimeError("no model")
        return answer

    monkeypatch.setattr(profile, "contradicting", asked)
    monkeypatch.setattr(profile, "INSTEAD_S", 0.05)
    memory = remembering()
    kind: Any = memory.kind("profile")
    shelf = memory.shelf(ANA, "profile")
    await kind.save(shelf, "Wants short answers")
    said = "Wants long answers"
    kept = await kind.save(shelf, said, instead=await kind.contradicted(shelf, said, ANA))
    assert await lines(kind, shelf) == left
    assert kept.before == ("Wants short answers" if answer == 0 else None)


async def test_a_full_profile_has_room_for_what_takes_a_place() -> None:
    memory = remembering(profile={"most": 1})
    kind: Any = memory.kind("profile")
    shelf = memory.shelf(ANA, "profile")
    old = await kind.save(shelf, "Wants short answers")
    with pytest.raises(MemoryRefused):
        await kind.save(shelf, "Wants long answers")
    await kind.save(shelf, "Wants long answers", instead=old.id)
    assert await lines(kind, shelf) == {"Wants long answers"}


async def test_what_the_project_names_is_never_remembered() -> None:
    memory = remembering(never={"what you own": r"\b(own|hold)s?\b.*\bshares\b"})
    line: Any = memory.kind("profile")
    word: Any = memory.kind("meanings")
    with pytest.raises(MemoryRefused, match="what you own is never remembered"):
        await line.save(memory.shelf(ANA, "profile"), "Holds many Shares of a ferry line")
    with pytest.raises(MemoryRefused, match="what you own"):
        await word.save(memory.shelf(ANA, "meanings"), "my line", "the ferry line I own shares of")
    await line.save(memory.shelf(ANA, "profile"), "Shares an office with the archive")


def test_a_broken_expression_is_refused_at_the_start() -> None:
    with pytest.raises(ValidationError, match="no regular expression"):
        MemoryConfig(never={"x": "("})
