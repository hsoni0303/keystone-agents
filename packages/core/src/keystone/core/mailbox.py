"""Messages that reach a call while it works, read before its next model call. A message from the person is never
lost: one sent to a member that has ended goes to the top agent, and one nobody read before the run ended is given
back (`close`), for the person to ask it as a question or drop it."""

from __future__ import annotations

import asyncio
import threading
from collections import defaultdict
from dataclasses import dataclass, field

from keystone.core.background import POLL_S
from keystone.core.hashing import new_id

TOP = ""
"""The top agent's call id."""


@dataclass(frozen=True)
class Letter:
    text: str
    from_person: bool = False
    by_agent: bool = False
    """An agent passes it on for the person: it is not lost either, but allows nothing."""
    id: str = field(default_factory=new_id)


class Mailbox:
    def __init__(self) -> None:
        self._pending: dict[str, list[Letter]] = defaultdict(list)
        self._lock = threading.Lock()
        self.closed = False

    def open(self) -> None:
        """Take messages (again: a run that waited for the person goes on with the same mailbox)."""
        self.closed = False

    def post(self, call_id: str, text: str, *, from_person: bool = False, by_agent: bool = False) -> Letter | None:
        """Leave a message for a call; None when the run is ending and nobody would read it."""
        with self._lock:
            if self.closed:
                return None
            letter = Letter(text, from_person, by_agent)
            self._pending[call_id].append(letter)
            return letter

    def take(self, call_id: str) -> list[Letter]:
        with self._lock:
            return self._pending.pop(call_id, [])

    async def wait(self, call_id: str, timeout: float) -> list[Letter]:
        """Messages for `call_id`, waiting up to `timeout` seconds for the first one."""
        waited = 0.0
        while not self.pending(call_id) and waited < timeout:
            await asyncio.sleep(POLL_S)
            waited += POLL_S
        return self.take(call_id)

    def pending(self, call_id: str) -> bool:
        return bool(self._pending.get(call_id))

    def unread(self) -> dict[str, list[Letter]]:
        """Every message still waiting to be read, by call."""
        with self._lock:
            return {call: list(letters) for call, letters in self._pending.items() if letters}

    def put_back(self, call_id: str, letters: list[Letter]) -> None:
        with self._lock:
            self._pending[call_id][:0] = letters

    def ended(self, call_id: str) -> None:
        """A member call ended: what the person sent it and it didn't read goes to the top agent."""
        with self._lock:
            left = [letter for letter in self._pending.pop(call_id, []) if letter.from_person]
            if left and call_id != TOP:
                self._pending[TOP].extend(left)

    def close(self) -> list[Letter]:
        """The run is ending: no more messages, and the person's that nobody read."""
        with self._lock:
            self.closed = True
            left = [letter for letters in self._pending.values() for letter in letters if letter.from_person]
            self._pending.clear()
            return left
