"""The work that agents gave away in chats of their own: how each stands, and what whoever works on it (the server) can
be asked."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from keystone.core.principal import Principal
from keystone.core.run import RunContext
from keystone.storage import Chat, Placed

State = Literal["queued", "held", "working", "waiting", "finished", "failed", "cancelled", "over"]
"""`held`: its turn comes after work that waits for the person; `waiting`: for the person; `over`: it ended, and nobody
knows how any more."""
GOING = ("queued", "working")


@dataclass(frozen=True)
class Work:
    placed: Placed
    id: str
    """The chat as its person knows it."""
    title: str
    agent: str
    state: State
    run_id: str | None = None
    """Its last run."""
    by_agent: bool = True
    """An agent asked what was worked on last, and not the person in that chat."""
    incognito: bool = False

    @property
    def thread(self) -> str:
        return self.placed.thread

    @property
    def going(self) -> bool:
        return self.state in GOING

    @property
    def over(self) -> bool:
        """Nothing more comes of it by itself: what waits for its result goes on without."""
        return self.state in ("finished", "failed", "cancelled", "over")

    @property
    def end(self) -> str | None:
        """Names this very end of it, so that it is told once; None while there is none."""
        return None if self.going or self.state in ("held", "over") else f"{self.run_id} {self.state}"


@dataclass(frozen=True)
class Talk:
    """A chat of the person's, and how it stands (`over`: nothing is known of its last question any more)."""

    chat: Chat
    state: State
    run_id: str | None = None

    @property
    def id(self) -> str:
        return self.chat.id

    @property
    def title(self) -> str:
        return self.chat.title

    @property
    def agent(self) -> str:
        return self.chat.agent

    @property
    def thread(self) -> str:
        return self.chat.thread

    @property
    def going(self) -> bool:
        return self.state in GOING


class Threads(Protocol):
    """What the server does with these chats."""

    def may(self, person: Principal, agent: str) -> bool:
        """Whether a person may talk to an agent of the project."""
        ...

    async def ask(self, person: Principal, id: str, title: str, agent: str, question: str, incognito: bool = False,
                  /, *, depth: str | None = None) -> None:
        """Ask a question in a new chat, once."""
        ...

    async def then(self, person: Principal, work: Work, text: str, *, id: str) -> None:
        """Ask it as the next question of that chat, once under this id. The chat goes on if it stood still."""
        ...

    async def hand_on(self, ctx: RunContext, to: str, question: Any, *, id: str) -> str:
        """Have an agent answer the question of this run (its message) in its place, once the run has ended, before
        anything that waits there. The run that will do it."""
        ...

    async def steer(self, work: Work, text: str) -> bool:
        """Send it to the agent at work there; False when nothing works there any more."""
        ...

    async def stop(self, work: Work | Talk) -> None: ...

    async def delete(self, person: Principal, work: Work | Talk) -> None: ...

    async def talks(self, person: Principal, words: list[str]) -> list[Talk]:
        """The person's chats, those put away too, the last used first; with `words`, those where they were said.
        Never one that was asked in as incognito, nor a run of a job."""
        ...

    async def set(self, talk: Talk, **changes: Any) -> None:
        """Set its `title`, `pinned` or `archived`."""
        ...

    async def stands(self, placed: Sequence[Placed]) -> list[Work]:
        """How each of these chats stands; those that were deleted are left out."""
        ...

    async def before(self, placed: Placed) -> list[Work]:
        """The work whose results this piece needs."""
        ...

    async def answer(self, person: Principal, work: Work | Talk) -> tuple[RunContext, dict[str, Any]]:
        """The record of its last answer, and a context with what that rests on."""
        ...

    async def usual(self, agent: str, depth: str | None) -> float | None:
        """How many seconds an agent's work of a depth mostly takes, once that is known."""
        ...

    async def waiting(self, person: Principal) -> list[dict[str, Any]]:
        """All that waits for the person."""
        ...
