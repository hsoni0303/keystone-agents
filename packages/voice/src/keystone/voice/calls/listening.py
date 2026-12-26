"""The ears of a call: from sound to what was said, as soon as somebody is done saying it. What they said so far is
written down at every pause, so it is there already when the pause turns out to be the end."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from keystone.voice.audio import wav_head
from keystone.voice.calls.activity import RATE, VoiceActivity
from keystone.voice.calls.turns import Turns
from keystone.voice.providers import Heard

LOOK_S, LOOK_OVER_US_S = 3.0, 0.8
"""How often a turn without a pause is written down, and one that began while the call spoke. When no words have come
since the last time, nobody speaks any more: it is the room."""
LONGEST_S = 60.0
"""A turn ends here, whatever goes on."""


@runtime_checkable
class TurnEnd(Protocol):
    """What decides when a turn is over: a model such as Smart Turn, in a class of your own."""

    async def pause(self, sound: bytes, text: str) -> float:
        """How many seconds of quiet end this turn, asked at each pause: few when they sound done, more when not.
        `sound` is the turn so far, 16-bit samples of one channel, `activity.RATE` a second."""
        ...


@dataclass(frozen=True)
class Always:
    """The same for every turn."""

    seconds: float

    async def pause(self, sound: bytes, text: str) -> float:
        return self.seconds


@dataclass(frozen=True)
class Turn:
    """Something a person said."""

    heard: Heard
    over_us: bool
    """They began while the call spoke."""
    quiet: float
    """Seconds since they were done."""
    sound: bytes = b""


@dataclass
class _Look:
    """The turn so far, being written down."""

    task: asyncio.Task[Heard]
    sound: bytes
    needs: float | None = None


@dataclass
class Listening:
    """`began`: called at once when somebody begins to speak; `so_far`: with what they said until now."""

    activity: VoiceActivity
    end: TurnEnd
    write_down: Callable[[bytes], Awaitable[Heard]]
    began: Callable[[], Awaitable[None]]
    so_far: Callable[[Heard], Awaitable[None]]
    speaks: Callable[[], bool]
    """Whether the call speaks now."""
    theirs: Callable[[bytes], bool] = lambda _: True
    over_us: bool = False
    turns: Turns = field(init=False)
    _look: _Look | None = None
    _before: Heard | None = None
    _looked_at: float = 0.0

    def __post_init__(self) -> None:
        self.turns = Turns(self.activity, self.theirs)

    async def feed(self, sound: bytes | None, seconds: float) -> Turn | None:
        """Hear this; None: nothing came for so long. What they said, once they are done."""
        for happened in [self.turns.nothing(seconds)] if sound is None else self.turns.feed(sound):
            if happened == "began":
                self.over_us, self._before, self._looked_at = self.speaks(), None, 0.0
                self._forget()
                await self.began()
            elif happened == "went_on":
                self._forget()
            elif happened == "paused":
                self._look_now()
        return await self._over() if self.turns.speaking else None

    def close(self) -> None:
        self._forget()

    def drop(self) -> None:
        """What is heard now is not theirs."""
        self._forget()
        self.turns.take()

    async def _over(self) -> Turn | None:
        look, turns = self._look, self.turns
        if turns.seconds >= LONGEST_S:
            look = look or self._look_now()
            await asyncio.wait([look.task])
        if look is None:
            if not turns.paused and turns.seconds - self._looked_at >= (LOOK_OVER_US_S if self.over_us else LOOK_S):
                self._look_now()
            return None
        if not look.task.done():
            return None
        heard = look.task.result()
        if turns.seconds >= LONGEST_S or (not turns.paused and heard == self._before):
            return self._take(heard)
        if not turns.paused or look.needs is None:
            if heard != self._before:
                await self.so_far(heard)
            if not turns.speaking:  # it was no turn of theirs
                return None
            self._before = heard
            if not turns.paused:
                self._look = None
                return None
            look.needs = await self.end.pause(look.sound, heard.text) if heard.text else 0.0
        return self._take(heard) if turns.quiet >= look.needs else None

    def _look_now(self) -> _Look:
        self._forget()
        sound = self.turns.sound
        self._looked_at = self.turns.seconds
        self._look = _Look(asyncio.create_task(self._written(sound)), sound)
        return self._look

    async def _written(self, sound: bytes) -> Heard:
        return await self.write_down(wav_head(RATE, len(sound)) + sound)

    def _forget(self) -> None:
        if self._look is not None:
            self._look.task.cancel()
            self._look = None

    def _take(self, heard: Heard) -> Turn:
        quiet = self.turns.quiet
        self._forget()
        return Turn(heard, self.over_us, quiet, self.turns.take())

