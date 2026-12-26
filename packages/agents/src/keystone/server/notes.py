"""Notes over HTTP, for their person: `GET/POST /notes`, `GET/PATCH/DELETE /notes/{id}`, and
`POST /threads/{thread_id}/messages/{message_id}/note`, which makes one from an answer."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.core.answers import question_id
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.notes import NoteError, Notes
from keystone.server.capabilities import NOTES, requires
from keystone.server.chats import Chats
from keystone.server.errors import refuse_with
from keystone.server.paging import Paged
from keystone.storage import Colour, Note

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(NOTES))]


class New(BaseModel):
    title: str
    text: str = ""
    colour: Colour | None = None
    thread_id: str | None = None


class Changed(BaseModel):
    title: str | None = None
    text: str | None = None
    colour: Colour | None = None


def _shown(note: Note) -> dict[str, Any]:
    return note.model_dump(mode="json", exclude={"owner", "thread"}) | {
        "thread_id": public_thread(note.thread) if note.thread else None}


def note_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    """`Notes` made for the Keystone before are used."""
    notes: Notes = keystone.service("notes", Notes)
    refuse_with(app, 422, NoteError)

    @app.get("/notes")
    async def listed(person: Person, page: Paged, search: str | None = None, thread_id: str | None = None
                     ) -> dict[str, Any]:
        """The last changed first, in pages; with `?search=` those with these words, the best first, and with
        `?thread_id=` those of one chat, all at once."""
        if search or thread_id:
            thread = thread_key(person, thread_id) if thread_id else None
            return {"notes": [_shown(n) for n in await notes.search(person, search, thread=thread)], "next": None}
        found, more = await page.of(partial((await notes.store()).page, person.hashed_id()),
                                    lambda n: (n.updated_at, n.id))
        return {"notes": [_shown(n) for n in found], "next": more}

    @app.post("/notes")
    async def add(body: New, person: Person) -> dict[str, Any]:
        """`thread_id`: the person's chat that it belongs to."""
        thread = (await chats.one(person, body.thread_id)).thread if body.thread_id else None
        return _shown(await notes.add(person, body.title, body.text, colour=body.colour, thread=thread))

    @app.post("/threads/{thread_id}/messages/{message_id}/note")
    async def from_answer(thread_id: str, message_id: str, person: Person, body: Changed | None = None
                          ) -> dict[str, Any]:
        """Of the answer with this id: the whole or the `text` given, under its question or the `title` given."""
        asked, chat = body or Changed(), await chats.one(person, thread_id)
        return _shown(await notes.from_answer(person, chat.thread, question_id(message_id), asked.title,
                                              asked.text))

    @app.get("/notes/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return _shown(await notes.get(person, id))

    @app.patch("/notes/{id}")
    async def change(id: str, body: Changed, person: Person) -> dict[str, Any]:
        return _shown(await notes.change(person, id, **body.model_dump()))

    @app.delete("/notes/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        await notes.delete(person, id)
        return {"deleted": True}
