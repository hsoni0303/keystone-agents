"""The work that agents gave away in chats of their own: how each stands, and what whoever works on it (the server) can
be asked."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from keystone.core.principal import Principal
from keystone.core.run import RunContext
from keystone.storage import Placed

State = Literal["queued", "working", "waiting", "finished", "failed", "cancelled", "over"]
"""`waiting`: for the person; `over`: it ended, and nobody knows how any more."""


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
    def going(self) -> bool:
        return self.state in ("queued", "working")

    @property
    def end(self) -> str | None:
        """Names this very end of it, so that it is told once; None while there is none."""
        return None if self.going or self.state == "over" else f"{self.run_id} {self.state}"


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

    async def stop(self, work: Work) -> None: ...

    async def delete(self, person: Principal, work: Work) -> None: ...

    async def stands(self, placed: Sequence[Placed]) -> list[Work]:
        """How each of these chats stands; those that were deleted are left out."""
        ...

    async def answer(self, person: Principal, work: Work) -> tuple[RunContext, dict[str, Any]]:
        """The record of its last answer, and a context with what that rests on."""
        ...

    async def usual(self, agent: str, depth: str | None) -> float | None:
        """How many seconds an agent's work of a depth mostly takes, once that is known."""
        ...

    async def waiting(self, person: Principal) -> list[dict[str, Any]]:
        """All that waits for the person."""
        ...
