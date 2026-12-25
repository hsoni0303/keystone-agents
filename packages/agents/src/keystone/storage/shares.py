"""Chats shared to be read: a copy of what was said, found by the hash of its key. The key itself is kept nowhere."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field

from keystone.core.principal import Owned
from keystone.core.results import utcnow
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, paged


class Said(BaseModel):
    """A question and its answer, as they were."""

    question: str
    answer: str
    at: datetime | None = None
    by_agent: bool = False
    """An agent asked it, not the person."""


class SharedFile(BaseModel):
    id: str
    name: str
    size: int


class Share(Owned):
    key_hash: str
    workspace: str
    """Whose signed-in people may read it, where it is open to those only."""
    thread: str
    title: str
    said: list[Said] = Field(default_factory=list)
    """Left out where shares are listed."""
    files: list[SharedFile] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime


class ShareStore(Protocol):
    async def keep(self, record: Share, *, most: int) -> bool:
        """Keep a new one; False when the person has `most` already."""
        ...

    async def opened(self, key_hash: str) -> Share | None:
        """The one with that key that has not ended."""
        ...

    async def page(self, owner: str, *, thread: str | None = None, limit: int = PAGE, after: Place | None = None
                   ) -> list[Share]:
        """The person's, or those of one chat, the newest first, without what was said."""
        ...

    async def delete(self, owner: str, id: str) -> Share | None: ...

    async def leave_chat(self, thread: str) -> list[str]:
        """The chat is deleted, and its shares with it; their ids."""
        ...

    async def end_old(self) -> list[str]:
        """Delete those whose day has come; their ids."""
        ...


def _listed(share: Share) -> Share:
    return share.model_copy(update={"said": []})


class SharesHere(OwnedHere[Share]):
    """Shares kept in this process."""

    async def opened(self, key_hash: str) -> Share | None:
        return next((s for s in self._kept.values() if s.key_hash == key_hash and s.expires_at > utcnow()), None)

    async def page(self, owner: str, *, thread: str | None = None, limit: int = PAGE, after: Place | None = None
                   ) -> list[Share]:
        return paged((_listed(s) for s in self._of(owner) if thread is None or s.thread == thread),
                     lambda s: (s.created_at, s.id), limit, after)

    async def leave_chat(self, thread: str) -> list[str]:
        return self._end([s.id for s in self._kept.values() if s.thread == thread])

    async def end_old(self) -> list[str]:
        return self._end([s.id for s in self._kept.values() if s.expires_at <= utcnow()])

    def _end(self, ids: list[str]) -> list[str]:
        for id in ids:
            del self._kept[id]
        return ids


class LastingShares(LastingOwned[Share]):
    record, table = Share, "keystone_share"
    columns = ("key_hash", "thread", "created_at", "expires_at")
    listed = "(body::jsonb - 'said') AS body"

    async def opened(self, key_hash: str) -> Share | None:
        return await self._one("key_hash = %s AND expires_at > %s", (key_hash, utcnow()))

    async def page(self, owner: str, *, thread: str | None = None, limit: int = PAGE, after: Place | None = None
                   ) -> list[Share]:
        return await self._page("owner = %s AND (%s::text IS NULL OR thread = %s)", (owner, thread, thread),
                                "created_at", limit, after)

    async def leave_chat(self, thread: str) -> list[str]:
        return await self._end("thread = %s", thread)

    async def end_old(self) -> list[str]:
        return await self._end("expires_at <= %s", utcnow())

    async def _end(self, where: str, value: Any) -> list[str]:
        rows = await self.storage.rows(f"DELETE FROM keystone_share WHERE {where} RETURNING id", (value,))  # noqa: S608
        return [row["id"] for row in rows]
