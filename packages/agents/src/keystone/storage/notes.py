"""The notes of people, in this process or in Postgres."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal, Protocol

from pydantic import Field

from keystone.core.principal import Owned
from keystone.core.results import utcnow
from keystone.core.sources import NamedSource
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, paged

Colour = Literal["white", "red", "orange", "yellow", "green", "teal", "blue", "purple", "pink"]


class Note(Owned):
    title: str
    text: str = ""
    colour: Colour | None = None
    """What its person gave it, for a client that shows notes as cards."""
    sources: list[NamedSource] = Field(default_factory=list)
    """What the answer it was made from rests on."""
    said_at: datetime | None = None
    """When that answer was given: its figures are from then."""
    thread: str | None = None
    """The chat the answer is in, as long as there is one."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class NoteStore(Protocol):
    async def keep(self, record: Note, *, most: int) -> bool:
        """Keep a new one; False when the person has `most` already."""
        ...

    async def get(self, owner: str, id: str) -> Note | None: ...

    async def change(self, owner: str, id: str, rule: Callable[[Note], Note]) -> Note | None: ...

    async def delete(self, owner: str, id: str) -> Note | None: ...

    async def page(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[Note]:
        """The person's, the last changed first."""
        ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted: its notes stay, without the way back to it."""
        ...


def _left(note: Note) -> Note:
    return note.model_copy(update={"thread": None})


class NotesHere(OwnedHere[Note]):
    """Notes kept in this process."""

    async def page(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[Note]:
        return paged(self._of(owner), lambda n: (n.updated_at, n.id), limit, after)

    async def leave_chat(self, thread: str) -> None:
        self._kept = {id: _left(n) if n.thread == thread else n for id, n in self._kept.items()}


class LastingNotes(LastingOwned[Note]):
    record, table = Note, "keystone_note"
    columns = ("thread", "updated_at")

    async def page(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[Note]:
        return await self._page("owner = %s", (owner,), "updated_at", limit, after)

    async def leave_chat(self, thread: str) -> None:
        for note in await self._all("thread = %s", (thread,)):
            await self.change(note.owner, note.id, _left)
