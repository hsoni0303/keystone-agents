"""What people are told that happened: one list for each, in this process or in Postgres. A notice is told once: its id
says what it is about."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import datetime
from typing import Literal, Protocol

from pydantic import Field

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.principal import Owned, public_thread
from keystone.core.results import utcnow
from keystone.core.words import phrase
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, paged

Kind = Literal["chat", "request", "todo", "standing", "brief", "several"]
SAID = {
    "finished": phrase("answered"), "failed": phrase("could not be answered"),
    "answer": phrase("waits for your answer"), "decide": phrase("waits for your decision"),
    "approved": phrase("approved"), "sent_back": phrase("sent back to you"), "done": phrase("done"),
    "accept": phrase("suggested for your list"), "check": phrase("a report to look at"),
    "draft.check": phrase("may or may not have gone out"),
    "news": phrase("something new"), "question": phrase("waits for your answer"),
    "trouble": phrase("could not do its work"), "paused": phrase("it stopped and waits"),
    "send": phrase("is with you to send"), "confirm": phrase("waits for your yes"),
    "due": phrase("is due"), "connect": phrase("has to be connected again"),
    "take": phrase("lets only a person in: take the computer"),
    "brief": phrase("is there"), "remind": phrase("still waits for your decision")}
"""What happened, or what the person has to do, in words (`Notice.what`, and `what` of `GET /waiting`, or its
`kind.what` where that is said in words of its own)."""
MORE, WAIT = phrase("and {} more"), phrase("{} requests wait for your decision")
HAPPENED = phrase("{} things happened")
MOST_LINES = 20


def notice_id(owner: str, *of: object) -> str:
    """The same for the same thing told to the same person."""
    return hashlib.sha256("/".join(map(str, (owner, *of))).encode()).hexdigest()[:24]


class Notice(Owned):
    kind: Kind
    """What it is about: a question asked in a chat, a request, an item of the to-do list, a standing
    agent, or their brief. `several`: sent in the place of those in `together`, and in no list."""
    what: str
    """What happened: how a question ended (`finished`, `failed`), or what the person has to do, as `GET /waiting`
    names it (`answer`, `decide`, `accept`, `check`; `remind` when they were told before), what a colleague did
    (`approved`, `sent_back`, `done`), whether a request worked (`outcome`), or what kind of
    news a standing agent has."""
    title: str
    text: str = ""
    about: str
    """The id of the request, item or standing agent; the stored chat."""
    waits: bool = False
    """The person has to do something."""
    thread: str | None = None
    """The stored chat it is in."""
    run_id: str | None = None
    at: datetime = Field(default_factory=utcnow)
    seen_at: datetime | None = None
    together: list[Notice] = Field(default_factory=list)
    """The notices that this one is sent for."""

    def line(self, display: Display = DEFAULT_DISPLAY) -> str:
        """What happened, in one line."""
        said = self.text.partition("\n")[0] if self.what == "outcome" else display.say(SAID.get(self.what, self.what))
        return f"{' '.join(self.title.split())}: {said}" + (f" ({self.text})" if self.what == "remind" else "")

    @property
    def chat(self) -> str | None:
        """The chat as its person's app knows it."""
        return public_thread(self.thread) if self.thread else None


def as_one(notices: Sequence[Notice], now: datetime, display: Display = DEFAULT_DISPLAY) -> Notice:
    """One to send for all of these, the oldest first."""
    if len(notices) == 1:
        return notices[0]
    held = sorted(notices, key=lambda n: n.at)
    lines = [f"- {n.line(display)}" for n in held[:MOST_LINES]]
    if len(held) > MOST_LINES:
        lines.append(f"- {display.say(MORE, len(held) - MOST_LINES)}")
    title = display.say(WAIT if {n.what for n in held} == {"remind"} else HAPPENED, len(held))
    return Notice(id=notice_id(held[0].owner, "several", *(n.id for n in held)), owner=held[0].owner, kind="several",
                  what="several", about="several", title=title, text="\n".join(lines),
                  waits=any(n.waits for n in held), at=now, together=held)


class NoticeStore(Protocol):
    async def tell(self, notice: Notice) -> bool:
        """Keep it; False when it was told already."""
        ...

    async def page(self, owner: str, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[Notice]:
        """The person's, the newest first."""
        ...

    async def seen(self, owner: str, now: datetime, ids: Sequence[str] | None = None) -> int:
        """Mark these as seen, or all; how many were new."""
        ...

    async def settle(self, kind: Kind, about: str, now: datetime) -> None:
        """Everybody who was told of it has seen that."""
        ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted, and what was told of it too."""
        ...

    async def drop_old(self, before: datetime) -> None: ...


class NoticesHere(OwnedHere[Notice]):
    """Notices kept in this process."""

    async def tell(self, notice: Notice) -> bool:
        return self._kept.setdefault(notice.id, notice) is notice

    async def page(self, owner: str, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[Notice]:
        return paged((n for n in self._of(owner) if not (unseen and n.seen_at)), lambda n: (n.at, n.id), limit, after)

    def _see(self, wanted: list[Notice], now: datetime) -> int:
        self._kept |= {n.id: n.model_copy(update={"seen_at": now}) for n in wanted}
        return len(wanted)

    async def seen(self, owner: str, now: datetime, ids: Sequence[str] | None = None) -> int:
        return self._see([n for n in self._of(owner) if n.seen_at is None and (ids is None or n.id in ids)], now)

    async def settle(self, kind: Kind, about: str, now: datetime) -> None:
        self._see([n for n in self._kept.values() if n.seen_at is None and (n.kind, n.about) == (kind, about)], now)

    async def leave_chat(self, thread: str) -> None:
        self._kept = {id: n for id, n in self._kept.items() if n.thread != thread}

    async def drop_old(self, before: datetime) -> None:
        self._kept = {id: n for id, n in self._kept.items() if n.at >= before}


class LastingNotices(LastingOwned[Notice]):
    record, table = Notice, "keystone_notice"
    columns = ("kind", "about", "thread", "at", "seen_at")
    listed = "(body::jsonb || jsonb_build_object('seen_at', seen_at)) AS body"

    async def tell(self, notice: Notice) -> bool:
        async with self.storage.connection() as conn:
            return await self._add(conn, notice, if_there="ON CONFLICT (id) DO NOTHING")

    async def page(self, owner: str, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[Notice]:
        return await self._page(f"owner = %s{' AND seen_at IS NULL' if unseen else ''}", (owner,), "at", limit, after)

    async def seen(self, owner: str, now: datetime, ids: Sequence[str] | None = None) -> int:
        given = None if ids is None else list(ids)
        return await self.storage.do(
            "UPDATE keystone_notice SET seen_at = %s WHERE owner = %s AND seen_at IS NULL "
            "AND (%s::text[] IS NULL OR id = ANY(%s))", (now, owner, given, given))

    async def settle(self, kind: Kind, about: str, now: datetime) -> None:
        await self.storage.do("UPDATE keystone_notice SET seen_at = %s WHERE kind = %s AND about = %s "
                              "AND seen_at IS NULL", (now, kind, about))

    async def leave_chat(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_notice WHERE thread = %s", (thread,))

    async def drop_old(self, before: datetime) -> None:
        await self.storage.do("DELETE FROM keystone_notice WHERE at < %s", (before,))
