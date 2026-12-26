"""The voice of a call: it speaks a sentence at a time while the next is being made, pauses at once when the person
speaks, and goes on or forgets the rest. It gives the line little more than is heard, so it knows how far it got."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from functools import partial
from typing import Literal

from keystone.core.errors import KeystoneError
from keystone.voice.audio import AHEAD, Making, ahead, begun
from keystone.voice.calls.echo import Echo
from keystone.voice.calls.parts import Line
from keystone.voice.voice import Voice
from keystone.voice.words import Spoken

log = logging.getLogger("keystone.voice")

AHEAD_S = 0.25
"""How much the line is given ahead of what is heard: enough for an uneven network, little to take back."""
STEP_S = 0.04
AGAIN_S = 0.3
"""Said once more when it goes on after a pause: the word it broke off in."""

WORDS_ON = 3

Kind = Literal["line", "answer", "question"]


class Ready:
    """Lines that are spoken often, made once: so they are heard at once, and also while no speech server answers."""

    def __init__(self, voice: Voice) -> None:
        self.voice = voice
        self._made: dict[tuple[str, str | None, str], bytes] = {}

    def get(self, text: str, language: str, by: str | None) -> bytes | None:
        return self._made.get((language, by, text))

    async def make(self, lines: Iterable[str], language: str, by: str | None) -> None:
        """One after another, beside everything else. What can't be made now is made when it is said."""
        for text in lines:
            if self.get(text, language, by) is None:
                try:
                    self._made[language, by, text] = b"".join(
                        [c async for c in sound_of(self.voice, text, language, by)])
                except KeystoneError as exc:
                    log.info("the lines of a call were not made ahead: %s", exc)
                    return


async def sound_of(voice: Voice, text: str, language: str, by: str | None) -> AsyncIterator[bytes]:
    first = True
    async for chunk in voice.read(Spoken((text,), more=False), voice=by, language=language, format="pcm"):
        yield begun(chunk, voice.tts.rate) if first else chunk
        first = False


@dataclass
class Saying:
    kind: Kind
    pieces: Sequence[str]
    language: str
    spoken: int = 0
    """Pieces that were heard to their end."""
    part: str = ""
    """What was heard of the one after them."""
    disturbed: bool = False
    """It was paused once, and went on."""
    first: Making | None = None
    """The sound of its first piece, made while something else is still said."""

    @property
    def heard(self) -> str:
        return " ".join([*self.pieces[:self.spoken], self.part]).strip()

    @property
    def whole(self) -> bool:
        return self.spoken == len(self.pieces)


class Mouth:
    def __init__(self, voice: Voice, line: Line, ready: Ready, by: str | None = None) -> None:
        self.voice, self.line, self.ready, self.by = voice, line, ready, by
        self.last: Saying | None = None
        """What it said last, or says now."""
        self.quiet_since = time.monotonic()
        self.asked_at = self.quiet_since
        """When the person was last done speaking."""
        self.echo = Echo(voice.tts.rate)
        self._queue: deque[Saying] = deque()
        self._more, self._may = asyncio.Event(), asyncio.Event()
        self._may.set()
        self._task: asyncio.Task[None] | None = None
        self._sound, self._at, self._furthest, self._until = bytearray(), 0, 0, 0.0
        self._begun, self._told = False, -1
        self._begun_with: deque[str] = deque(maxlen=2)
        """The last pieces of which something was heard."""
        self._second = voice.tts.rate * 2

    @property
    def busy(self) -> bool:
        """It speaks, is held up in it, or has something to say."""
        return self._task is not None or bool(self._queue)

    @property
    def speaking(self) -> bool:
        """Something is heard, or was when it was paused."""
        return self._task is not None and self._begun

    @property
    def lately(self) -> str:
        """The words that may come back from the person's loudspeaker now: the last ones they heard, and the next few,
        for how far it is can only be estimated."""
        *before, now = self._begun_with or [""]
        heard = len(self._heard_of(now, max(self._at - self._bytes(self._ahead), self._furthest)).split())
        return " ".join([*before, *now.split()[:heard + WORDS_ON]])

    def say(self, kind: Kind, pieces: Sequence[str], language: str) -> Saying:
        """Say it after what is being said."""
        saying = Saying(kind, pieces, language)
        if pieces:
            if len(self._queue) < AHEAD:
                saying.first = Making(partial(self._made, pieces[0], language))
            self._queue.append(saying)
            self._more.set()
        return saying

    def has(self, text: str) -> bool:
        """It is saying this, or will."""
        now = [self.last] if self._task is not None and self.last is not None else []
        return any(text in saying.pieces for saying in (*now, *self._queue))

    async def pause(self) -> None:
        """Be silent now, and stay so until `go_on` or `drop`."""
        if not self._may.is_set():
            return
        self._may.clear()
        if self.speaking and self.last is not None:
            at = self._at - self._bytes(self._ahead)
            if not self.last.whole:
                self.last.part = self._heard_of(self.last.pieces[self.last.spoken], at)
            self._furthest = max(at, self._furthest)
            self._at, self._until = max(0, at - self._bytes(AGAIN_S)), time.monotonic()
            self.quiet_since = self._until
            await self.line.hush()

    def go_on(self) -> None:
        if self.speaking and self.last is not None and not self._may.is_set():
            self.last.disturbed = True
        self._may.set()

    async def drop(self, *kinds: Kind) -> Saying | None:
        """Forget what it was saying and had to say, or only what is of these kinds. The last of that which was not
        heard to its end, with how much of it was."""
        def goes(saying: Saying) -> bool:
            return not kinds or saying.kind in kinds

        gone = [s for s in self._queue if goes(s)]
        self._queue = deque(s for s in self._queue if not goes(s))
        if self._task is not None and self.last is not None and goes(self.last):
            gone.insert(0, self.last)
        for saying in gone:
            if saying.first is not None:
                saying.first.forget()
        if gone and gone[0] is self.last and self._task is not None:
            await self.pause()
            self._task.cancel()
            self._task = None
            self._may.set()
        return next((s for s in reversed(gone) if not s.whole), None)

    async def run(self) -> None:
        """Speak for as long as the call lasts."""
        try:
            while True:
                while not self._queue:
                    self._more.clear()
                    await self._more.wait()
                said = self.last = self._queue.popleft()
                self._begun, self._told = False, -1
                task = self._task = asyncio.create_task(self._say(said))
                await asyncio.wait([task])
                if self._task is task:
                    self._task = None
                self.quiet_since = time.monotonic()
                if self._begun:
                    await self.line.show("said", kind=said.kind, text=said.heard, whole=said.whole)
                if not task.cancelled() and (exc := task.exception()) is not None:
                    await self._failed(exc)
        finally:
            if self._task is not None:
                self._task.cancel()
            for saying in self._queue:
                if saying.first is not None:
                    saying.first.forget()

    async def _failed(self, exc: BaseException) -> None:
        if not isinstance(exc, KeystoneError):
            raise exc
        log.warning("a call could not say something: %s", exc)
        await self.line.show("error", code=exc.code, reason=exc.message, fix=exc.fix)

    async def _say(self, saying: Saying) -> None:
        made = [partial(self._made, piece, saying.language) for piece in saying.pieces]
        if saying.first is not None:
            made[0] = partial(self._first, saying.first)
        sounds = ahead(made)
        async with aclosing(sounds):  # type: ignore[type-var]
            async for sound in sounds:
                self._sound, self._at, self._furthest = bytearray(), 0, 0
                async for chunk in sound:
                    self._sound += chunk
                    await self._play(saying)
                await self._play(saying, to_the_end=True)
                saying.spoken, saying.part = saying.spoken + 1, ""

    @staticmethod
    async def _first(made: Making) -> AsyncIterator[bytes]:
        async for chunk in made.sound():
            yield chunk
        await made.task

    async def _made(self, text: str, language: str) -> AsyncIterator[bytes]:
        if (made := self.ready.get(text, language, self.by)) is not None:
            yield made
            return
        async for chunk in sound_of(self.voice, text, language, self.by):
            yield chunk

    async def _play(self, saying: Saying, *, to_the_end: bool = False) -> None:
        """Give the line what there is of the piece, no faster than it is heard."""
        step = self._bytes(STEP_S)
        while True:
            await self._may.wait()
            left = len(self._sound) - self._at
            if left < step and not (to_the_end and left > 1):
                if not to_the_end or (rest := self._until - time.monotonic()) <= 0:
                    return
                await asyncio.sleep(rest)
                continue
            if self._told < saying.spoken:
                await self._begins(saying)
            chunk = bytes(self._sound[self._at:self._at + min(step, left // 2 * 2)])
            self._at += len(chunk)
            self._until = max(self._until, time.monotonic()) + len(chunk) / self._second
            self.echo.played(chunk)
            await self.line.play(chunk)
            await asyncio.sleep(max(self._until - time.monotonic() - AHEAD_S, 0))

    async def _begins(self, saying: Saying) -> None:
        self._told, first, self._begun = saying.spoken, not self._begun, True
        self._begun_with.append(saying.pieces[saying.spoken])
        await self.line.show("saying", kind=saying.kind, text=saying.pieces[saying.spoken],
                             after=round(time.monotonic() - self.asked_at, 2) if first else None)

    @property
    def _ahead(self) -> float:
        """Seconds the line was given that are not heard yet."""
        return max(self._until - time.monotonic(), 0.0)

    def _heard_of(self, piece: str, at: int) -> str:
        """The whole words of a piece they heard, when its sound is this far."""
        heard = piece[:round(len(piece) * max(at, 0) / max(len(self._sound), 1))]
        return heard if len(heard) == len(piece) or " " not in piece else heard.rpartition(" ")[0]

    def _bytes(self, seconds: float) -> int:
        return int(seconds * self._second) // 2 * 2
