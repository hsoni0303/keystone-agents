"""The agents that people made, which chats are theirs, and whom of the project's team a person removed."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol

from pydantic import Field

from keystone.core.principal import Owned
from keystone.core.results import utcnow
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, newest, paged


class OwnAgent(Owned):
    name: str
    does: str
    """In one sentence, what it is for."""
    label: str = ""
    """Its trade in a word or two, for a list of them."""
    instructions: str = ""
    """How it works, in its person's words."""
    tools: list[str] = Field(default_factory=list)
    """What it was given of the tools of the project's agent that stands for it."""
    depth: str | None = None
    """How deep it works where nobody says."""
    look: str = ""
    """How the person's app shows it: whatever the app makes of it."""
    members: list[str] = Field(default_factory=list)
    """It is a group chat of these others."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class OwnAgentStore(Protocol):
    async def keep(self, record: OwnAgent, *, most: int) -> bool:
        """Keep a new one; False when the person has `most` already."""
        ...

    async def get(self, owner: str, id: str) -> OwnAgent | None: ...

    async def all(self, owner: str) -> list[OwnAgent]:
        """The person's, the oldest first."""
        ...

    async def change(self, owner: str, id: str, rule: Callable[[OwnAgent], OwnAgent]) -> OwnAgent | None: ...

    async def delete(self, owner: str, id: str) -> OwnAgent | None:
        """Its chats stay, and stay its own."""
        ...

    async def put(self, thread: str, agent: str) -> str:
        """A chat (its stored thread) is this agent's from now on, unless it was another's: whose it is."""
        ...

    async def of(self, threads: Sequence[str]) -> dict[str, str]:
        """Whose each of these chats is, where it is an own agent's; that one may be gone."""
        ...

    async def chats(self, agent: str, *, limit: int = PAGE, after: Place | None = None) -> list[tuple[datetime, str]]:
        """Its chats, the last begun first."""
        ...

    async def forget(self, thread: str) -> None: ...

    async def removed(self, owner: str) -> set[str]:
        """The project's agents that this person does without."""
        ...

    async def remove(self, owner: str, agent: str, *, back: bool = False) -> None: ...


def _begun(agent: OwnAgent) -> tuple[datetime, str]:
    return agent.created_at, agent.id


class OwnAgentsHere(OwnedHere[OwnAgent]):
    """Kept in this process."""

    def __init__(self) -> None:
        super().__init__()
        self._chats: dict[str, tuple[str, datetime]] = {}
        self._removed: dict[str, set[str]] = {}

    async def all(self, owner: str) -> list[OwnAgent]:
        return sorted(self._of(owner), key=_begun)

    async def put(self, thread: str, agent: str) -> str:
        return self._chats.setdefault(thread, (agent, utcnow()))[0]

    async def of(self, threads: Sequence[str]) -> dict[str, str]:
        return {t: self._chats[t][0] for t in threads if t in self._chats}

    async def chats(self, agent: str, *, limit: int = PAGE, after: Place | None = None) -> list[tuple[datetime, str]]:
        return paged([(at, thread) for thread, (of, at) in self._chats.items() if of == agent], lambda c: c, limit,
                     after)

    async def forget(self, thread: str) -> None:
        self._chats.pop(thread, None)

    async def removed(self, owner: str) -> set[str]:
        return set(self._removed.get(owner, ()))

    async def remove(self, owner: str, agent: str, *, back: bool = False) -> None:
        there = self._removed.setdefault(owner, set())
        (there.discard if back else there.add)(agent)


class LastingOwnAgents(LastingOwned[OwnAgent]):
    record, table = OwnAgent, "keystone_own_agent"

    async def all(self, owner: str) -> list[OwnAgent]:
        return sorted(await self._all("owner = %s", (owner,)), key=_begun)

    async def put(self, thread: str, agent: str) -> str:
        await self.storage.do("INSERT INTO keystone_own_chat (thread, agent, at) VALUES (%s, %s, now()) "
                              "ON CONFLICT (thread) DO NOTHING", (thread, agent))
        return (await self.of([thread]))[thread]

    async def of(self, threads: Sequence[str]) -> dict[str, str]:
        rows = await self.storage.rows("SELECT thread, agent FROM keystone_own_chat WHERE thread = ANY(%s)",
                                       (list(threads),))
        return {row["thread"]: row["agent"] for row in rows}

    async def chats(self, agent: str, *, limit: int = PAGE, after: Place | None = None) -> list[tuple[datetime, str]]:
        page, place = newest("at", limit, after, id="thread")
        query = "SELECT at, thread FROM keystone_own_chat WHERE agent = %s" + page  # noqa: S608 - fixed text
        return [(row["at"], row["thread"]) for row in await self.storage.rows(query, (agent, *place))]

    async def forget(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_own_chat WHERE thread = %s", (thread,))

    async def removed(self, owner: str) -> set[str]:
        rows = await self.storage.rows("SELECT agent FROM keystone_removed WHERE owner = %s", (owner,))
        return {row["agent"] for row in rows}

    async def remove(self, owner: str, agent: str, *, back: bool = False) -> None:
        await self.storage.do("DELETE FROM keystone_removed WHERE owner = %s AND agent = %s" if back else
                              "INSERT INTO keystone_removed (owner, agent) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                              (owner, agent))
