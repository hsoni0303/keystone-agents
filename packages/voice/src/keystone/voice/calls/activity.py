"""Whether somebody speaks in a moment of sound. Ours needs no model file: a voice is louder than the room, whose noise
is learnt as it goes on, and its vowels swing with a pitch, which rain, hiss and a knock don't. A model such as Silero
VAD is a class of your own with the same shape."""

from __future__ import annotations

import array
import math
from collections import deque
from collections.abc import Callable
from operator import add, mul
from typing import Protocol, runtime_checkable

from keystone.core.plugins import Registry, registry

RATE = 16_000
"""Samples a second of what a call hears: 16 bits each, one channel."""


@runtime_checkable
class VoiceActivity(Protocol):
    samples: int
    """How long a moment is: 320 samples are 20 ms, and Silero VAD takes 512."""

    def heard(self, moment: bytes) -> float:
        """How sure it is that somebody speaks in this moment, 0 to 1. Moments come in their order, so it may learn
        from those before."""
        ...


ACTIVITY: Registry[Callable[[], VoiceActivity]] = registry("voice_activity")

QUIETEST_DB = 20.0
"""Below this it is silence, however quiet the room (a sample is at most 90 dB): a muted microphone sends zeros, and
after it any breath would count as loud."""
ROOM_S = 3.0
"""The quietest tenth of so long is the room: people breathe more often than that."""
PITCH = range(10, 50)
"""Steps of 1/4000 s between two swings of a voice: 80 to 400 a second."""
SPAN = 110
"""Samples (at 4000 a second) in which a swing is looked for."""

OVER_ROOM_DB = 3.0
"""What is hardly louder than the room belongs to it, whatever its pitch: a fan and a fridge hum like a vowel."""
LOUD_COUNTS = 1.5
"""However loud, what has no pitch is no voice: a knock, a clap, rain."""


def loudness(samples: array.array[int] | list[int]) -> float:
    """In dB, where a single step of a sample is 0."""
    return 10 * math.log10(max(sum(map(mul, samples, samples)) / max(len(samples), 1), 1e-6))


@ACTIVITY.register("loudness")
class Loudness:
    samples = 320

    def __init__(self) -> None:
        self._last = [0] * (self.samples // 4)
        self._lately: deque[float] = deque(maxlen=5)
        self._levels: deque[float] = deque(maxlen=int(ROOM_S * RATE / self.samples))

    def heard(self, moment: bytes) -> float:
        samples = array.array("h", moment)
        if not any(samples):  # muted: it says nothing of the room
            return 0.0
        half = list(map(add, samples[0::2], samples[1::2]))
        now = list(map(add, half[0::2], half[1::2]))
        level = max(loudness(half) - 6.0, QUIETEST_DB)
        self._lately.append(level)
        self._levels.append(sum(self._lately) / len(self._lately))
        room = sorted(self._levels)[len(self._levels) // 10]
        swing = self._swing(self._last + now)
        self._last = now
        if level - room < OVER_ROOM_DB:
            return 0.0
        sign = min((level - room - 6) / 2, LOUD_COUNTS) + (swing - 0.5) * 10
        return 1 / (1 + math.exp(-sign / 4))

    @staticmethod
    def _swing(samples: list[int]) -> float:
        """How well 40 ms of sound repeat themselves at a voice's pitch: 1 for a pure vowel."""
        middle = sum(samples) / len(samples)
        level = [s - middle for s in samples]
        first = level[:SPAN]
        power, best = sum(map(mul, first, first)), 0.0
        for step in PITCH:
            later = level[step:step + SPAN]
            alike = sum(map(mul, first, later))
            if alike > 0:
                best = max(best, alike / math.sqrt(power * sum(map(mul, later, later)) + 1e3))
        return best
