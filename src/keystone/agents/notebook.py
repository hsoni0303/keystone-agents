"""What the members of a run's teams told and asked each other, and who waits for whose answer.

A question may be waited for, but never in a circle: before a call waits, the calls it would wait for are followed to
those they wait for in turn, and one that would come back to itself goes on instead. Looking and noting the wait are one
step, so no two calls can close a circle between them."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

ALL = "all"


@dataclass
class Note:
    by: str
    """The call that wrote it, by its whole id."""
    to: tuple[str, ...]
    """The calls it is for, by whole id; a member that has not begun is named, and its next call reads it."""
    named: str
    """Whom its writer named."""
    text: str
    """Its references as the lead of both reads them."""
    asks: bool = False
    outside: bool = False
    """Its writer had read content from outside."""
    answer: str | None = None
    read: set[str] = field(default_factory=set)


@dataclass
class Notebook:
    notes: list[Note] = field(default_factory=list)
    waits: list[tuple[str, frozenset[str]]] = field(default_factory=list)
    """Each call that waits now, and for which: any of them may answer."""

    def add(self, note: Note) -> Note:
        self.notes.append(note)
        return note

    def written_by(self, call: str) -> int:
        return sum(1 for note in self.notes if note.by == call)

    def unread(self, call: str, member: str) -> list[Note]:
        """What a call has not read yet, of the notes to it or to the member it is a call of."""
        lead = _lead(call)
        return [note for note in self.notes if call not in note.read and note.by != call and _lead(note.by) == lead
                and (call in note.to or member in note.to) and not (note.asks and note.answer is not None)]

    def asked(self, by: str, of: str, member: str) -> Note | None:
        """The question of one call that another still owes an answer."""
        return next((note for note in self.notes if note.asks and note.answer is None and note.by == by
                     and (of in note.to or member in note.to)), None)

    def open_questions(self, call: str) -> list[Note]:
        return [note for note in self.notes if note.asks and note.answer is None and note.by == call]

    def circle(self, call: str, on: Iterable[str]) -> bool:
        """Whether `call`, waiting for these, would wait for itself."""
        found, ahead = set[str](), list(on)
        while ahead:
            if (one := ahead.pop()) == call:
                return True
            if one not in found:
                found.add(one)
                ahead += [other for waiting, others in self.waits if waiting == one for other in others]
        return False

    def waits_now(self, call: str) -> bool:
        return any(waiting == call for waiting, _ in self.waits)

    @contextmanager
    def waiting(self, call: str, on: Iterable[str]) -> Iterator[bool]:
        """`call` waits for these meanwhile. False: it would wait for itself, so it must not."""
        wait = (call, frozenset(on))
        if self.circle(*wait):
            yield False
            return
        self.waits.append(wait)
        try:
            yield True
        finally:
            self.waits.remove(wait)


def _lead(call: str) -> str:
    return call.rpartition(".")[0]
