"""A person's notes, and the tool with which an agent reads them. Only the person writes one."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, Any

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.context.ranking import BM25, ranked, words
from keystone.core.check import named_by
from keystone.core.errors import KeystoneError, NotFoundError, existing
from keystone.core.hashing import new_id
from keystone.core.holding import refused
from keystone.core.looking_back import as_then, written_then
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, own_tool
from keystone.notes.config import NotesConfig
from keystone.storage import Colour, LastingNotes, Note, NotesHere, NoteStore
from keystone.storage.shared import StoreInUse
from keystone.tools import NOTE_TOOLS, READ_NOTES

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST_TITLE = 200


class NoteError(KeystoneError):
    code = "note.refused"


class Notes:
    def __init__(self, keystone: Keystone, config: NotesConfig | Mapping[str, Any] | None = None, *,
                 store: NoteStore | None = None) -> None:
        """`config`: the project's `notes:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(NotesConfig, "notes", keystone.project, config)
        self.store: StoreInUse[NoteStore] = StoreInUse(keystone, store, NotesHere, LastingNotes)
        keystone.services["notes"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.builder.defined_tools.setdefault(READ_NOTES, _reading(self))
        keystone.builder.forget()

    def __bool__(self) -> bool:
        """Whether the project uses notes: it has the section, or an agent has the tool."""
        return self.keystone.features.notes and (
            self.given or named_by(NOTE_TOOLS, self.keystone.agents))

    async def add(self, person: Principal, title: str, text: str = "", **more: Any) -> Note:
        """A new note. `more`: its colour, and what one made from an answer says of that."""
        note = Note(id=new_id(), owner=person.hashed_id(), **self._checked(title=title, text=text),
                    **more)
        if not await (await self.store()).keep(note, most=self.config.most):
            raise NoteError(f"there are {self.config.most} notes already", fix="delete some first")
        return note

    async def from_answer(self, person: Principal, thread: str, question: str, title: str | None = None,
                          text: str | None = None) -> Note:
        """A note of an answer in one of the person's chats (its stored thread), with what it rests on and its day.
        `question`: the id of the question; `text`: a part of the answer, else all of it."""
        turn = next((t for t in await self.keystone.turns(thread) if t.get("id") == question and t.get("text")), None)
        if turn is None:
            raise NotFoundError("there is no such answer in this chat")
        return await self.add(person, title or _short(turn["question"]), turn["text"] if text is None else text,
                              sources=turn.get("sources") or [], said_at=turn.get("at"), thread=thread)

    async def get(self, person: Principal, id: str) -> Note:
        return existing(await (await self.store()).get(person.hashed_id(), id), f"note '{id}'")

    async def change(self, person: Principal, id: str, *, colour: Colour | None = None, **changes: str | None) -> Note:
        """Its `title`, `text` or `colour`; a colour alone leaves it in its place. What it says of the answer it was
        made from stays."""
        kept: dict[str, Any] = dict(self._checked(**{k: v for k, v in changes.items() if v is not None}))
        kept |= ({"updated_at": utcnow()} if kept else {}) | ({"colour": colour} if colour else {})
        return existing(await (await self.store()).change(
            person.hashed_id(), id, lambda n: n.model_copy(update=kept)), f"note '{id}'")

    async def delete(self, person: Principal, id: str) -> None:
        existing(await (await self.store()).delete(person.hashed_id(), id), f"note '{id}'")

    async def search(self, person: Principal, asked: str | None = None, *, thread: str | None = None) -> list[Note]:
        """Those that share a word with what was asked, the best first; all without it, the last changed first.
        `thread`: only those that belong to this stored chat."""
        there = await (await self.store()).page(person.hashed_id(), limit=self.config.most)
        there = [n for n in there if thread is None or n.thread == thread]
        if not asked:
            return there
        scores = BM25([words(f"{n.title} {n.text}") for n in there]).scores(words(asked))
        return [there[i] for i in ranked(scores)]

    def _checked(self, **said: str) -> dict[str, str]:
        kept = {k: " ".join(v.split()) if k == "title" else v.strip() for k, v in said.items()}
        if kept.get("title") == "":
            raise NoteError("a note needs a title")
        for field, most in (("title", LONGEST_TITLE), ("text", self.config.chars)):
            if len(kept.get(field, "")) > most:
                raise NoteError(f"the {field} of a note may have {most:,} characters")
        return kept

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).leave_chat(thread)


def _short(question: str) -> str:
    line = " ".join(question.split())
    return line if len(line) <= LONGEST_TITLE else line[:LONGEST_TITLE - 2].rsplit(" ", 1)[0] + " …"


def _shown(ctx: RunContext, note: Note) -> tuple[str, str]:
    """A note as an agent reads it, and the id it is held under."""
    text: dict[str, Any] = {"title": note.title, "text": note.text}
    if note.sources:
        text["sources"] = [s.name for s in note.sources]
    return written_then(ctx, "note", note.said_at or note.updated_at, text, source=READ_NOTES, args={"note": note.id})


def _reading(notes: Notes) -> BaseTool:
    async def read_notes(runtime: Runtime, search: Annotated[str | None, Field(description=(
            "words that the note has; leave it out for the notes changed last"))] = None) -> tuple[str, dict[str, Any]]:
        """Read the notes that the person keeps: texts of their own and answers they put aside. Use it when they
        speak of a note, or of something they kept or wrote down."""
        ctx = current(runtime)
        found = await notes.search(ctx.principal, search)
        if not found:
            return refused("No note has those words. Try others, or none for the last ones." if search else
                           "The person has no notes.")
        most = notes.config.hits
        left = f"{len(found) - most} more are not shown: search with other words." if len(found) > most else ""
        return as_then(f"The person's notes. {left}".strip(), [_shown(ctx, note) for note in found[:most]])

    return own_tool(read_notes, holds=True, needs_person=True)
