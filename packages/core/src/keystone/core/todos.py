"""An item on a person's to-do list, and the rules for changing it. An agent suggests items and says how the work on one
went; only the person takes one on, completes it or drops it."""

from __future__ import annotations

from datetime import date, datetime
from typing import Final, Literal

from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.principal import Owned
from keystone.core.results import utcnow
from keystone.core.strict import Strict

State = Literal["suggested", "open", "later", "done", "dropped"]
LIVE: Final[tuple[State, ...]] = ("suggested", "open", "later")
LONGEST_TITLE, LONGEST_NOTE = 160, 4_000


class TodoError(KeystoneError):
    code = "todo.refused"


class Todo(Owned):
    title: str
    note: str = ""
    state: State = "open"
    due: date | None = None
    channel: str | None = None
    by_agent: bool = False
    """An agent wrote its words. They stay an agent's until the person writes them anew."""
    thread: str | None = None
    """The chat it was written down in (its stored thread)."""
    run_id: str | None = None
    work: str | None = None
    """The chat an agent works on it in (its stored thread)."""
    report: str | None = None
    """What an agent last said of the work, until the person has decided what it means."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def live(self) -> bool:
        return self.state in LIVE


class TodoEdit(Strict):
    """What a person changes; only what is given."""

    title: str | None = None
    note: str | None = None
    due: date | None = None
    channel: str | None = None
    state: Literal["open", "later", "done", "dropped"] | None = None


def titled(title: str) -> str:
    said = " ".join(title.split())
    if not said or len(said) > LONGEST_TITLE:
        raise TodoError(f"a title has 1 to {LONGEST_TITLE} characters")
    return said


def noted(note: str) -> str:
    if len(note.strip()) > LONGEST_NOTE:
        raise TodoError(f"a note fits in {LONGEST_NOTE} characters")
    return note.strip()


def edited(todo: Todo, edit: TodoEdit) -> Todo:
    """As its person changes it. Whatever they decide, they have read what was reported."""
    given = {name: getattr(edit, name) for name in edit.model_fields_set}
    changes = {name: value for name, value in given.items() if value is not None or name in ("due", "channel")}
    if "title" in changes:
        changes["title"] = titled(changes["title"])
    if "note" in changes:
        changes["note"] = noted(changes["note"])
    if {"title", "note"} <= set(changes) or (changes.get("title") and not todo.note):
        changes["by_agent"] = False
    if "state" in changes:
        changes["report"] = None
    return todo.model_copy(update=changes | {"updated_at": utcnow()})


def reported(todo: Todo, report: str) -> Todo:
    """An agent says how the work went. The item stays as it is: what that means is the person's to say."""
    if todo.state not in ("open", "later"):
        raise TodoError(f"'{todo.title}' is {todo.state}", fix="tell the person in the answer")
    return todo.model_copy(update={"report": noted(report), "updated_at": utcnow()})
