"""What a call needs from outside: a line, on which sound comes and goes, and work, which answers. The server's line is
a WebSocket and its work a chat of the person; the same call goes over WebRTC, or a telephone, with a line of your
own."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, Protocol


class Line(Protocol):
    def sound(self) -> AsyncIterator[bytes | Literal["hush"] | None]:
        """What the person's microphone hears, as it comes: 16-bit samples of one channel, `activity.RATE` a second.
        None each half second in which nothing came; `hush` when they press a button to silence the call. It ends when
        they hang up."""
        ...

    async def play(self, sound: bytes) -> None:
        """Let them hear this next: 16-bit samples of one channel, `voice.tts.rate` a second. It is given little more
        than a quarter of a second ahead."""
        ...

    async def hush(self) -> None:
        """Be silent now: forget what was given to play and has not been heard."""
        ...

    async def show(self, what: str, **facts: Any) -> None:
        """Something for the person's screen; `server.calls` lists what there is."""
        ...


@dataclass(frozen=True)
class Waiting:
    """What the agents wait for, as the person is asked it."""

    id: str
    question: str
    """Of an action: what would be done, in words."""
    options: tuple[str, ...] = ()
    action: bool = False
    """It is to be agreed to, not answered."""
    secret: bool = False
    """The answer is something nobody should say aloud."""
    by_voice: bool = True
    """False: it takes the screen, as several actions at once do."""


@dataclass(frozen=True)
class News:
    """Something that happened in the chat: work `began`, a `member` of the team was asked (`text`: its label), a
    checked sentence of the answer is there while the rest is written (`part`), all of the checked `answer` is there,
    it `waits` for the person, it `failed` (`text`: why), it was `stopped`, or something said was `unread` when the
    work ended (`text`)."""

    kind: Literal["began", "member", "part", "answer", "waits", "failed", "stopped", "unread"]
    text: str = ""
    waiting: Waiting | None = None


class Work(Protocol):
    @property
    def going(self) -> bool:
        """Agents work in this chat now."""
        ...

    def news(self) -> AsyncIterator[News]:
        """What happens in the chat, for as long as the call lasts, whoever began it."""
        ...

    async def ask(self, question: str, *, interrupted: str | None = None) -> None:
        """Begin to work on a question. `interrupted`: how much of the last answer they had heard when they spoke;
        empty: nothing of it. None: they weren't kept from it."""
        ...

    async def add(self, text: str) -> bool:
        """Give the working agent something more; False when it can't be reached."""
        ...

    async def stop(self) -> None:
        """Stop what works."""
        ...

    async def settle(self, waiting: Waiting, answer: str | bool) -> bool:
        """Answer what the chat waits for: in words, or whether an action may be done. False: it waits no more."""
        ...
