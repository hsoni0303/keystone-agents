"""Where drafts wait for their person, in this process or in Postgres. A change is a rule applied to the draft as it
stands (`keystone.connectors.sending`)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from keystone.core.connectors import WAITING, Draft
from keystone.storage.database import counted
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, one_at_a_time, paged

DraftRule = Callable[[Draft], Draft]
Claim = Callable[[Draft, int], Draft]
"""Takes a draft for sending, given how many its owner has sent lately."""
UNSENT = ("draft", "failed", "discarded")


class DraftStore(Protocol):
    async def add(self, draft: Draft) -> Draft:
        """Keep a new one; the one of that id, if there is one."""
        ...

    async def get(self, owner: str, id: str) -> Draft | None: ...

    async def change(self, owner: str, id: str, rule: DraftRule) -> Draft | None:
        """Apply a rule; what the rule raises leaves it as it was."""
        ...

    async def claim(self, owner: str, id: str, claim: Claim, *, since: datetime) -> Draft | None:
        """Apply a claim, told how many drafts of that owner were claimed since then. Nobody claims two at once."""
        ...

    async def page(self, owner: str, *, waiting: bool, limit: int = PAGE, after: Place | None = None
                   ) -> list[Draft]:
        """Those that wait for their person, or those that are over; the last changed first."""
        ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted: what was drafted there and never sent goes with it."""
        ...


class DraftsHere(OwnedHere[Draft]):
    """Drafts kept in this process."""

    async def add(self, draft: Draft) -> Draft:
        return self._kept.setdefault(draft.id, draft)

    async def claim(self, owner: str, id: str, claim: Claim, *, since: datetime) -> Draft | None:
        lately = sum(d.claimed_at is not None and d.claimed_at > since for d in self._of(owner))
        return await self.change(owner, id, lambda draft: claim(draft, lately))

    async def page(self, owner: str, *, waiting: bool, limit: int = PAGE, after: Place | None = None
                   ) -> list[Draft]:
        return paged((d for d in self._of(owner) if (d.state in WAITING) == waiting),
                     lambda d: (d.changed_at, d.id), limit, after)

    async def leave_chat(self, thread: str) -> None:
        self._kept = {id: d.model_copy(update={"thread": None}) if d.thread == thread else d
                      for id, d in self._kept.items() if not (d.thread == thread and d.state in UNSENT)}


class LastingDrafts(LastingOwned[Draft]):
    record, table = Draft, "keystone_draft"
    columns = ("state", "thread", "claimed_at", "changed_at")

    async def add(self, draft: Draft) -> Draft:
        async with self.storage.connection() as conn:
            await self._add(conn, draft, if_there="ON CONFLICT (id) DO NOTHING")
        return await self.get(draft.owner, draft.id) or draft

    async def claim(self, owner: str, id: str, claim: Claim, *, since: datetime) -> Draft | None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_draft", owner)
            lately = await counted(conn, "keystone_draft WHERE owner = %s AND claimed_at > %s", (owner, since))
            return await self._change(conn, owner, id, lambda draft: claim(draft, lately))

    async def page(self, owner: str, *, waiting: bool, limit: int = PAGE, after: Place | None = None
                   ) -> list[Draft]:
        return await self._page("owner = %s AND (state = ANY(%s)) = %s", (owner, list(WAITING), waiting),
                                "changed_at", limit, after)

    async def leave_chat(self, thread: str) -> None:
        async with self.storage.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM keystone_draft WHERE thread = %s AND state = ANY(%s)",
                               (thread, list(UNSENT)))
            rows = await (await conn.execute("SELECT owner, id FROM keystone_draft WHERE thread = %s",
                                             (thread,))).fetchall()
            for row in rows:
                await self._change(conn, row["owner"], row["id"], lambda d: d.model_copy(update={"thread": None}))
