"""When a person begins to speak and when they are quiet again, told by the sound's own time and not by the clock."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from typing import Literal

from keystone.voice.calls.activity import RATE, VoiceActivity

LEAD_S = 0.3
"""Sound kept from before somebody was found to speak: words begin softly."""
BEGIN_S = 0.12
"""A single short "stop" is no longer than that."""
BEGIN_WITHIN_S = 0.4
"""Somebody speaks once so much of so long was a voice."""
BEGIN_SURE_S, BEGIN_LIKELY_S = 0.08, 0.2
"""Or so much surely was, and so much more was likely one: a "stop" has one short vowel."""
PAUSE_S = 0.3
SURE, STILL = 0.5, 0.35
"""How sure one must be that somebody begins to speak, and that they still do."""

Happened = Literal["began", "paused", "went_on"]


class Turns:
    """Cuts what is heard into turns. It says when somebody began, paused and went on; whoever decides that a turn is
    over takes it (`take`)."""

    def __init__(self, activity: VoiceActivity, theirs: Callable[[bytes], bool] = lambda _: True) -> None:
        """`theirs`: whether a voice in this moment can be theirs, and is not the call's own."""
        self.activity, self.theirs = activity, theirs
        self.moment_s = activity.samples / RATE
        self._size = activity.samples * 2
        self._rest = bytearray()
        self._before: deque[bytes] = deque(maxlen=round((LEAD_S + BEGIN_WITHIN_S) / self.moment_s))
        self._lately: deque[float] = deque(maxlen=round(BEGIN_WITHIN_S / self.moment_s))
        self._turn: bytearray | None = None
        self.quiet = 0.0
        """Seconds since they last spoke in this turn."""

    @property
    def speaking(self) -> bool:
        return self._turn is not None

    @property
    def paused(self) -> bool:
        return self.speaking and self.quiet >= PAUSE_S

    @property
    def sound(self) -> bytes:
        """The turn so far."""
        return bytes(self._turn or b"")

    @property
    def seconds(self) -> float:
        """How long it is."""
        return len(self._turn or b"") / 2 / RATE

    def feed(self, sound: bytes) -> Iterator[Happened]:
        self._rest += sound
        while len(self._rest) >= self._size:
            moment = bytes(self._rest[:self._size])
            del self._rest[:self._size]
            if (happened := self._heard(moment)) is not None:
                yield happened

    def _heard(self, moment: bytes) -> Happened | None:
        sure = self.activity.heard(moment)
        if not self.theirs(moment):
            sure = 0.0
        if self._turn is None:
            self._before.append(moment)
            self._lately.append(sure)
            if not self._begins():
                return None
            self._turn, self.quiet = bytearray(b"".join(self._before)), 0.0
            return "began"
        self._turn += moment
        if sure < STILL:
            return self.nothing(self.moment_s)
        went_on, self.quiet = self.paused, 0.0
        return "went_on" if went_on else None

    def _begins(self) -> bool:
        surely, likely = (sum(one >= least for one in self._lately) * self.moment_s for least in (SURE, STILL))
        return surely >= BEGIN_S or (surely >= BEGIN_SURE_S and likely >= BEGIN_LIKELY_S)

    def nothing(self, seconds: float) -> Happened | None:
        """So long nobody spoke: also where no sound came at all, as from a microphone that was switched off."""
        if self._turn is None or self.paused:
            self.quiet += seconds
            return None
        self.quiet += seconds
        return "paused" if self.paused else None

    def take(self) -> bytes:
        """The turn, which is over: what comes next is a new one."""
        sound, self._turn, self.quiet = self.sound, None, 0.0
        self._before.clear()
        self._lately.clear()
        return sound
