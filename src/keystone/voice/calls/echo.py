"""The call's own voice, back from the person's loudspeaker. How loud it comes back, against how loud it was, is learnt
while the call speaks; a person is who is louder than that. Devices that cancel their echo leave nothing to learn."""

from __future__ import annotations

import array
import time
from collections import deque

from keystone.voice.calls.activity import loudness

WITHIN_S = 1.0
"""Sound given to the line is back by then: what is given ahead, the network and the room."""
HEARD_FROM_DB = 30.0
"""Fainter than this it is not heard from a loudspeaker."""
LOUDER_DB = 4.0
ENOUGH, MOST = 15, 250
"""Moments after which one knows how loud it comes back, and those one goes by: the last five seconds of speaking."""


class Echo:
    def __init__(self) -> None:
        self._played: deque[tuple[float, float]] = deque()
        self._known: deque[float] = deque(maxlen=MOST)
        self._open: deque[float] = deque(maxlen=MOST)
        """Of moments of which it is not known yet whose they are."""

    def played(self, sound: bytes) -> None:
        self._played.append((time.monotonic(), loudness(array.array("h", sound))))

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
