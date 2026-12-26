"""`GET /waiting`: everything that waits for the person, in one list. Nothing is kept for it: each entry is read from
where it lives, as it stands now, so it is gone when the person has dealt with it there."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel

from keystone.core.clock import today
from keystone.core.connectors import title_of
from keystone.core.principal import Principal, public_thread
from keystone.server.auth import Person
from keystone.server.capabilities import (
    ACCOUNTS,
    CALENDAR,
    CHAT,
    COMPUTER,
    MAIL,
    REQUESTS,
    STANDING,
    TODOS,
    features_on,
)
from keystone.server.chats import Chats

if TYPE_CHECKING:
    from keystone.agents import Keystone

LOOKS_BACK = 200
"""Requests of each kind and standing agents looked through, the newest first."""


class Waits(BaseModel):
    kind: Literal["chat", "request", "standing", "todo", "draft", "account", "computer"]
    what: Literal["answer", "decide", "send", "confirm", "accept", "check", "due", "connect", "take"]
    """What the person has to do: answer a question or an approval in a chat, decide on or send a request, confirm a
    standing agent, accept a suggested item, look at a report on one, or do one whose day has come; send a drafted
    mail or event, or look whether one went out; connect an account again that doesn't let us in any more; take the
    computer, where a site (`title`) lets only a person in and the chat (`id`) waits for it."""
    id: str
    title: str
    since: datetime
    detail: str | None = None


def waiting_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> Callable[[Principal], Awaitable[list[Waits]]]:
    """Returns what the route shows of a person."""

    async def in_chats(person: Principal) -> list[Waits]:
        return [Waits(kind="chat", what="answer", id=c.id, title=c.title, since=c.updated_at)
                for _, c in await chats.recent(person) if c.status == "waiting"]

    async def in_requests(person: Principal) -> list[Waits]:
        book = keystone.requests
        decide, mine = await asyncio.gather(book.page(person, "waiting", limit=LOOKS_BACK),
                                            book.page(person, "mine", limit=LOOKS_BACK))
        found = [("decide", r) for r in decide] + [("send", r) for r in mine if r.status in ("draft", "sent_back")]
        return [Waits.model_validate({"kind": "request", "what": what, "id": r.id, "title": r.title,
                                      "since": r.updated_at}) for what, r in found]

    async def in_standing(person: Principal) -> list[Waits]:
        found = await keystone.services["standing"].page(person, limit=LOOKS_BACK)
        return [Waits(kind="standing", what="confirm", id=a.id, title=a.name, since=a.created_at)
                for a in found if a.state == "proposed"]

    async def in_todos(person: Principal) -> list[Waits]:
        day, found = today(keystone.context(person)), []
        for t in await keystone.services["todos"].live(person):
            what = ("accept" if t.state == "suggested" else "check" if t.report is not None
                    else "due" if t.state == "open" and t.due is not None and t.due <= day else None)
            if what is not None:
                found.append(Waits.model_validate({"kind": "todo", "what": what, "id": t.id, "title": t.title,
                                                   "since": t.updated_at, "detail": t.report}))
        return found

    async def in_outbox(person: Principal) -> list[Waits]:
        found = await keystone.services["connectors"].outbox.page(person, limit=LOOKS_BACK)
        return [Waits(kind="draft", what="check" if d.now == "unknown" else "send", id=d.id, since=d.changed_at,
                      title=title_of(d.content), detail=d.outcome)
                for d in found if d.now != "sending"]

    async def in_accounts(person: Principal) -> list[Waits]:
        accounts = keystone.services["connectors"].accounts
        return [Waits(kind="account", what="connect", id=c.id, title=c.account, since=c.updated_at,
                      detail=c.sign_in_again)
                for c in await accounts.all(person.hashed_id()) if c.sign_in_again]

    async def on_computers(person: Principal) -> list[Waits]:
        return [Waits(kind="computer", what="take", id=public_thread(w.thread or ""), title=w.site, since=w.since)
                for w in keystone.computers.wanting(person)]

    sources: dict[str, Callable[[Principal], Awaitable[list[Waits]]]] = {
        CHAT: in_chats, REQUESTS: in_requests, STANDING: in_standing, TODOS: in_todos,
        ACCOUNTS: in_accounts, COMPUTER: on_computers}

    async def everything(person: Principal) -> list[Waits]:
        """The newest first."""
        await keystone.refresh()
        on = features_on(keystone, app.state.config, person)
        reads = [read for feature, read in sources.items() if feature in on]
        reads += [in_outbox] if on & {MAIL, CALENDAR} else []
        found = await asyncio.gather(*(read(person) for read in reads))
        return sorted((w for part in found for w in part), key=lambda w: w.since, reverse=True)

    @app.get("/waiting")
    async def waiting(person: Person) -> dict[str, Any]:
        """The newest first."""
        return {"waiting": await everything(person)}

    return everything
