"""Binders over HTTP, for their person: `GET/POST /binders`, `GET/PATCH/DELETE /binders/{id}`, the chats in one
(`GET /binders/{id}/threads`), its files (`GET/POST /binders/{id}/files`, `GET/DELETE /binders/{id}/files/{file_id}`),
and which one a chat is in (`GET/PUT /threads/{thread_id}/binder`)."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from keystone.binders import BinderError, Binders
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.documents import Attachment
from keystone.server.capabilities import BINDERS, FILES, require, requires
from keystone.server.chats import Chats
from keystone.server.errors import body_within, refuse_with
from keystone.server.files import sent_as_file
from keystone.server.paging import Paged
from keystone.storage import Binder

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(BINDERS))]


class New(BaseModel):
    name: str
    about: str = ""
    instructions: str = ""


class Changed(BaseModel):
    name: str | None = None
    about: str | None = None
    instructions: str | None = None


class Where(BaseModel):
    binder: str | None
    """A binder's id; null takes the chat out of its binder."""


async def _key(id: str, person: Person, request: Request) -> str:
    """What a binder's files are kept under, for its person only."""
    binders: Binders = request.app.state.keystone.services["binders"]
    return binders.key(person, (await binders.get(person, id)).id)


Key = Annotated[str, Depends(_key)]


def _shown(binder: Binder) -> dict[str, Any]:
    return binder.model_dump(mode="json", exclude={"owner"})


def binder_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    """`Binders` made for the Keystone before are used."""
    binders: Binders = keystone.service("binders", Binders)
    keystone.services["channels"].on_open.append(binders.follow)
    refuse_with(app, 422, BinderError)

    @app.get("/binders")
    async def listed(person: Person) -> list[dict[str, Any]]:
        return [_shown(b) for b in await binders.all(person)]

    @app.post("/binders")
    async def add(body: New, person: Person) -> dict[str, Any]:
        return _shown(await binders.add(person, body.name, body.about, body.instructions))

    @app.get("/binders/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return _shown(await binders.get(person, id))

    @app.patch("/binders/{id}")
    async def change(id: str, body: Changed, person: Person) -> dict[str, Any]:
        return _shown(await binders.change(person, id, **body.model_dump()))

    @app.delete("/binders/{id}")
    async def delete(id: str, person: Person, chats_too: bool = False) -> dict[str, bool]:
        """With its files and what was remembered for it alone. Its chats stay, in no binder, unless `chats_too`."""
        await binders.get(person, id)
        if chats_too:
            await _delete_chats(binders, chats, person, id)
        await binders.delete(person, id)
        return {"deleted": True}

    @app.get("/binders/{id}/threads")
    async def in_it(id: str, person: Person, page: Paged) -> dict[str, Any]:
        """Its chats as `GET /threads` lists them, the last put there first."""
        await binders.get(person, id)
        found, more = await page.of(partial((await binders.store()).chats, id), lambda f: (f.at, f.thread))
        there = await asyncio.gather(*(chats.store.get(f.thread) for f in found))
        return {"threads": await chats.summaries([c for c in there if c is not None]), "next": more}

    @app.get("/threads/{thread_id}/binder")
    async def where(thread_id: str, person: Person) -> dict[str, Any]:
        found = await (await binders.store()).of(thread_key(person, thread_id))
        return {"thread_id": thread_id, "binder": found.id if found else None}

    @app.put("/threads/{thread_id}/binder")
    async def put(thread_id: str, body: Where, person: Person) -> dict[str, Any]:
        """Also before the chat's first question, which then reads the binder already."""
        await chats.refuse_deleted(person, thread_id)
        await binders.put(person, thread_key(person, thread_id), body.binder)
        return {"thread_id": thread_id, "binder": body.binder}

    _file_routes(app, binders)


async def _delete_chats(binders: Binders, chats: Chats, person: Principal, id: str) -> None:
    store, after = await binders.store(), None
    while found := await store.chats(id, after=after):
        for filed in found:
            if await chats.store.get(filed.thread) is not None:
                await chats.delete(person, public_thread(filed.thread))
        after = (found[-1].at, found[-1].thread)


def _file_routes(app: FastAPI, binders: Binders) -> None:
    store = binders.files

    @app.get("/binders/{id}/files")
    async def files(key: Key) -> list[Attachment]:
        return store.list(key)

    @app.post("/binders/{id}/files", status_code=201)
    async def add(name: str, request: Request, key: Key, person: Person) -> Attachment:
        """The file is the request's body, as for a file attached to a chat."""
        require(app, FILES, person)
        return await store.add(key, name, await body_within(request, store.config.max_bytes, "files.refused", "a file"))

    @app.get("/binders/{id}/files/{file_id}")
    async def download(file_id: str, key: Key) -> FileResponse:
        return sent_as_file(store, key, file_id)

    @app.delete("/binders/{id}/files/{file_id}")
    async def remove(file_id: str, key: Key) -> Attachment:
        return store.remove(key, file_id)
