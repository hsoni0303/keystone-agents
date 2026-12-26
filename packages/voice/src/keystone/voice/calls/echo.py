"""The call's own voice, back from the person's loudspeaker. How loud it comes back, against how loud it was, is learnt
while the call speaks; a person is who is louder than that. Devices that cancel their echo leave nothing to learn.

Until that is known, and for what a device cancels only in part, the sound itself tells: its wave is that of what was
played, a little later. A few tenths of a second do, before there are words to compare, and a recognizer hears words in
such a scrap that nobody said."""

from __future__ import annotations

import array
import math
import time
from collections import deque
from collections.abc import Sequence
from itertools import accumulate, pairwise
from operator import mul, sub

from keystone.voice.calls.activity import RATE, loudness

WITHIN_S = 1.0
"""Sound given to the line is back by then: what is given ahead, the network and the room."""
HEARD_FROM_DB = 30.0
"""Fainter than this it is not heard from a loudspeaker."""
LOUDER_DB = 4.0
ENOUGH, MOST = 15, 250
"""Moments after which one knows how loud it comes back, and those one goes by: the last five seconds of speaking."""

WAVE_RATE = 2_000
"""Samples a second that waves are compared by: a voice's vowels, which every loudspeaker plays."""
PIECE_S, SHORTEST_S, STEP_S = 0.4, 0.1, 0.02
KEPT_S = 4.0
SAME_WAVE = 0.6
"""How alike, of 1, two waves are at their best when one is the other come back. Another voice, or the same with other
words, stays under that over 0.4 seconds; over 0.2 one in fifty doesn't."""
AS_LOUD_DB = 12.0
"""What is so much fainter than the loudest piece says nothing about whose the rest is."""


def _thin(sound: Sequence[int], rate: int) -> list[float]:
    """The same wave with few samples a second."""
    ends = [round(i * rate / WAVE_RATE) for i in range(len(sound) * WAVE_RATE // rate + 1)]
    sums = [0, *accumulate(sound)]
    return [(sums[b] - sums[a]) / (b - a) for a, b in pairwise(ends)]


def _level(wave: Sequence[float]) -> float:
    return 10 * math.log10(sum(map(mul, wave, wave)) / len(wave) + 1)


def _alike(piece: Sequence[float], whole: Sequence[float]) -> float:
    """How well the piece fits the whole where it fits best, however loud either is."""
    n, power = len(piece), sum(map(mul, piece, piece))
    powers, best = [0.0, *accumulate(map(mul, whole, whole))], 0.0
    for at in range(len(whole) - n + 1):
        there = powers[at + n] - powers[at]
        if there > n:
            best = max(best, abs(math.sumprod(piece, whole[at:at + n])) / math.sqrt(there * power + 1))
    return best


class Echo:
    def __init__(self, rate: int = RATE) -> None:
        """`rate`: samples a second of what is played."""
        self._rate = rate
        self._wave: deque[float] = deque(maxlen=round(KEPT_S * WAVE_RATE))
        """What was played last."""
        self._played: deque[tuple[float, float]] = deque()
        self.played_s = 0.0
        """Seconds of sound that were played in this call."""
        self._known: deque[float] = deque(maxlen=MOST)
        self._open: deque[float] = deque(maxlen=MOST)
        """Of moments of which it is not known yet whose they are."""

    def played(self, sound: bytes) -> None:
        samples = array.array("h", sound)
        self._played.append((time.monotonic(), loudness(samples)))
        self.played_s += len(samples) / self._rate
        self._wave.extend(_thin(samples, self._rate))

    def comes_back(self, sound: bytes) -> bool:
        """Whether this is what was played last. Every loud piece of it must be: a person who speaks into it is one."""
        played, heard = list(self._wave), _thin(array.array("h", sound), RATE)
        # differences: without the hum of the room
        played, heard = [list(map(sub, wave[1:], wave)) for wave in (played, heard)]
        size, shortest, step = (round(s * WAVE_RATE) for s in (PIECE_S, SHORTEST_S, STEP_S))
        levels = [_level(heard[at:at + step]) for at in range(0, len(heard), step)]
        loud = [i for i, level in enumerate(levels) if level >= max(levels) - AS_LOUD_DB]
        if not played or not loud or not max(levels):
            return False
        # the silence before and after was not played
        heard = heard[loud[0] * step:(loud[-1] + 1) * step]
        pieces = [heard[at:at + size] for at in range(0, max(len(heard) - size, 0), size)] + [heard[-size:]]
        least, padded = max(map(_level, pieces)) - AS_LOUD_DB, [*[0.0] * step, *played, *[0.0] * size]
        return len(heard) >= shortest and all(
            _alike(piece, padded) >= SAME_WAVE for piece in pieces if _level(piece) >= least)

    def theirs(self, moment: bytes) -> bool:
        """Whether this is louder than the call's own voice can be. While the call is quiet everything is theirs."""
        since = time.monotonic() - WITHIN_S
        while self._played and self._played[0][0] < since:
            self._played.popleft()
        ours = max((loud for _, loud in self._played), default=0.0)
        if ours < HEARD_FROM_DB:
            return True
        back = loudness(array.array("h", moment)) - ours
        if len(self._known) >= ENOUGH and back <= sorted(self._known)[int(len(self._known) * 0.9)] + LOUDER_DB:
            self._known.append(back)
            return False
        self._open.append(back)
        return True

    def learn(self, *, ours: bool) -> None:
        """What was taken for a person turned out to be nobody, or to be one."""
        if ours:
            self._known.extend(self._open)
        self._open.clear()
