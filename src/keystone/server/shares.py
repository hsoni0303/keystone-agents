"""Chats shared to be read, over HTTP. For their person: `GET/POST /threads/{thread_id}/shares`, `GET /shares`,
`DELETE /shares/{id}`. For whoever has the link: `GET /shared` and `GET /shared/files/{file_id}`, with the key in the
header `x-keystone-share` and never in an address, so that no log or history keeps it."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from keystone.core.principal import Principal, public_thread
from keystone.server.auth import who
from keystone.server.capabilities import SHARES, requires
from keystone.server.chats import Chats
from keystone.server.errors import refuse_with
from keystone.server.files import AS_A_FILE
from keystone.server.paging import Page, Paged
from keystone.shares import ShareError, Shares
from keystone.storage import Share

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(SHARES))]
UNLISTED = {"X-Robots-Tag": "noindex, nofollow, noarchive"}
"""No search engine keeps it, should one ever get here."""


class New(BaseModel):
    days: int | None = None
    files: list[str] = Field(default_factory=list)
    """The ids of the chat's files that go along (`file1`, `artifact1`)."""


def _shown(share: Share) -> dict[str, Any]:
    """A share as its person sees it."""
    return share.model_dump(mode="json", include={"id", "title", "files", "created_at", "expires_at"}) | {
        "thread_id": public_thread(share.thread)}


async def _opened(request: Request, x_keystone_share: Annotated[str, Header()] = "") -> Share:
    """The share of the key that was sent."""
    shares: Shares = request.app.state.keystone.services["shares"]
    if shares.config.open_to == "anyone":
        return await shares.opened(x_keystone_share, None)
    return await shares.opened(x_keystone_share, await requires(SHARES)(request, await who(request)))


Opened = Annotated[Share, Depends(_opened)]


def share_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> Shares:
    """`Shares` made for the Keystone before are used. It has work to do beside the routes (`watch`)."""
    shares: Shares = keystone.service("shares", Shares)
    refuse_with(app, 422, ShareError)

    async def listed(person: Principal, page: Page, thread: str | None = None) -> dict[str, Any]:
        found, more = await page.of(partial((await shares.store()).page, person.hashed_id(), thread=thread),
                                    lambda s: (s.created_at, s.id))
        return {"shares": [_shown(s) for s in found], "next": more}

    @app.post("/threads/{thread_id}/shares")
    async def share(thread_id: str, person: Person, body: New | None = None) -> dict[str, Any]:
        """A link to what is answered in the chat until now. Its key is told here only."""
        asked, chat = body or New(), await chats.one(person, thread_id)
        if await chats.incognito(person, chat):
            raise ShareError("an incognito chat can't be shared")
        made = await shares.share(person, chat.thread, chat.title, days=asked.days, files=asked.files)
        return _shown(made.share) | {"key": made.key, "link": shares.link(made.key)}

    @app.get("/threads/{thread_id}/shares")
    async def of_chat(thread_id: str, person: Person, page: Paged) -> dict[str, Any]:
        return await listed(person, page, (await chats.one(person, thread_id)).thread)

    @app.get("/shares")
    async def of_person(person: Person, page: Paged) -> dict[str, Any]:
        return await listed(person, page)

    @app.delete("/shares/{id}")
    async def end(id: str, person: Person) -> dict[str, bool]:
        await shares.end(person, id)
        return {"deleted": True}

    @app.get("/shared")
    async def read(share: Opened, response: Response) -> dict[str, Any]:
        """The title, the questions and answers as they were, and the files that were shared along: nothing else of the
        chat, and not who shared it."""
        response.headers.update(UNLISTED)
        return share.model_dump(mode="json", include={"title", "said", "files", "created_at", "expires_at"})

    @app.get("/shared/files/{file_id}")
    async def shared_file(file_id: str, share: Opened) -> FileResponse:
        file, path = shares.file(share, file_id)
        return FileResponse(path, filename=file.name, media_type="application/octet-stream",
                            headers=AS_A_FILE | UNLISTED)

    return shares
