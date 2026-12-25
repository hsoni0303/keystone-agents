"""The skills people wrote, in this process or in Postgres."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from pydantic import Field

from keystone.core.principal import Owned
from keystone.core.results import utcnow
from keystone.storage.owned import LastingOwned, OwnedHere


class Skill(Owned):
    name: str
    when: str
    """When to use it: what an agent decides by."""
    text: str
    on: bool = True
    """Off: kept, and no agent is told of it."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SkillStore(Protocol):
    async def keep(self, record: Skill, *, most: int) -> bool:
        """Keep a new one; False when the person has `most` already."""
        ...

    async def get(self, owner: str, id: str) -> Skill | None: ...

    async def change(self, owner: str, id: str, rule: Callable[[Skill], Skill]) -> Skill | None: ...

    async def delete(self, owner: str, id: str) -> Skill | None: ...

    async def all(self, owner: str) -> list[Skill]:
        """The person's, by name."""
        ...


def _named(skill: Skill) -> tuple[str, str]:
    return skill.name.casefold(), skill.id


class SkillsHere(OwnedHere[Skill]):
    """Skills kept in this process."""

    async def all(self, owner: str) -> list[Skill]:
        return sorted(self._of(owner), key=_named)


class LastingSkills(LastingOwned[Skill]):
    record, table = Skill, "keystone_skill"

    async def all(self, owner: str) -> list[Skill]:
        return sorted(await self._all("owner = %s", (owner,)), key=_named)
