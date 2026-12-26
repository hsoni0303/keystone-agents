"""The person watches the computer's screen, and works it while it is in their hand. Their client speaks VNC (RFB, as
noVNC does) through us to the screen; what it would press, type or paste is let through only while they have it."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from keystone.computer.computers import Computer
from keystone.computer.machine import ComputerRefusedError

TICKET_S = 30.0
CHUNK = 65_536
MOST_PASTED = 1_000_000
_OPENING = (12, 1, 1)
"""What a client says first: the version, no password, and that others may watch too."""
_FIXED = {0: 20, 3: 10, 4: 8, 5: 6, 150: 10, 250: 4, 255: 12}
"""How long a message of each type is; the others say it themselves."""
_ACTS = frozenset({4, 5, 6, 250, 251, 255})
"""Keys, mouse, what is pasted, and what would switch the machine off or change its screen."""
_MORE_BUTTONS = -316
"""An extension that makes mouse messages longer: the screen isn't told that the client knows it."""


class NotVncError(ValueError):
    """What came is no VNC."""


@dataclass
class ClientSays:
    """Reads what the client sends, message by message, however it was cut up on the way."""

    _left: bytearray = field(default_factory=bytearray)
    _opened: int = 0
    acted: bool = False
    """The person has pressed, typed, pointed or pasted something since this was last set back."""

    def take(self, data: bytes, *, may_act: bool) -> bytes:
        """What of it goes on to the screen."""
        self._left += data
        on = bytearray()
        while (size := self._size()) is not None and len(self._left) >= size:
            message = bytes(self._left[:size])
            del self._left[:size]
            if self._opened < len(_OPENING):
                self._opened += 1
                on += message
            elif message[0] not in _ACTS or may_act:
                self.acted = self.acted or message[0] in _ACTS
                on += _without_more_buttons(message) if message[0] == 2 else message
        return bytes(on)

    def _size(self) -> int | None:
        """How long the next message is; None while that can't be told yet."""
        said = self._left
        if self._opened < len(_OPENING):
            return _OPENING[self._opened]
        if not said:
            return None
        kind = said[0]
        if kind in _FIXED:
            return _FIXED[kind]
        if kind == 2:
            return 4 + 4 * int.from_bytes(said[2:4]) if len(said) >= 4 else None
        if kind == 6:
            return 8 + self._pasted(said) if len(said) >= 8 else None
        if kind == 248:
            return 9 + said[8] if len(said) >= 9 else None
        if kind == 251:
            return 8 + 16 * said[6] if len(said) >= 8 else None
        raise NotVncError(f"no VNC message of type {kind}")

    @staticmethod
    def _pasted(said: bytearray) -> int:
        size = abs(int.from_bytes(said[4:8], signed=True))
        if size > MOST_PASTED:
            raise NotVncError("too much was pasted at once")
        return size


def _without_more_buttons(message: bytes) -> bytes:
    kinds = [message[i:i + 4] for i in range(4, len(message), 4)]
    kept = [k for k in kinds if int.from_bytes(k, signed=True) != _MORE_BUTTONS]
    return message[:2] + len(kept).to_bytes(2) + b"".join(kept)


class Tickets:
    """A web socket can't carry a sign-in header from a browser: the person gets a word that opens it once, soon."""

    def __init__(self) -> None:
        self._open: dict[str, tuple[float, Computer]] = {}

    def give(self, computer: Computer) -> str:
        now = time.monotonic()
        self._open = {word: one for word, one in self._open.items() if one[0] > now}
        word = secrets.token_urlsafe(32)
        self._open[word] = (now + TICKET_S, computer)
        return word

    def take(self, word: str) -> Computer:
        end, computer = self._open.pop(word, (0.0, None))
        if computer is None or end < time.monotonic():
            raise ComputerRefusedError("that ticket is used or too old", fix="ask for another: POST /computer/view")
        return computer


async def watch(computer: Computer, receive: Callable[[], Awaitable[bytes]], send: Callable[[bytes], Awaitable[None]]
                ) -> None:
    """Join a client to the screen until either goes."""
    line = await asyncio.create_subprocess_exec(
        *computer.machine.by_hand("view"), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    assert line.stdin is not None
    assert line.stdout is not None
    screen, to_screen, says = line.stdout, line.stdin, ClientSays()

    async def there() -> None:
        while True:
            data = says.take(await receive(), may_act=computer.hand == "person")
            computer.watched = time.monotonic()
            if says.acted:  # only looking keeps no computer on: a client asks for pictures as long as it is open
                computer.used, says.acted = computer.watched, False
            to_screen.write(data)
            await to_screen.drain()

    async def back() -> None:
        while data := await screen.read(CHUNK):
            await send(data)

    ways = [asyncio.create_task(there()), asyncio.create_task(back())]
    try:
        await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # before anything is waited for: a view that is cancelled again meanwhile leaves no process behind
        with contextlib.suppress(ProcessLookupError):
            line.kill()
        for way in ways:
            way.cancel()
        await asyncio.wait(ways)
        for way in ways:
            _ = way.cancelled() or way.exception()  # looked at: a client that went away is no error
        await line.wait()
