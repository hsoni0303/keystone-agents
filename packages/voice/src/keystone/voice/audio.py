"""Sound while it is still being made."""

from __future__ import annotations

import array
import asyncio
import io
import struct
import wave
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import aclosing

ENDLESS = 0xFFFFFFFF
"""The size a WAV file gives when it isn't known yet: players then play for as long as sound comes."""
FAINT, LOUD = 1000, 16_000
"""Samples below the first are no speech yet; the loudest ones of clear speech are about the second."""
QUIET_S = 0.5
"""Quiet at the end of a clip that a voice is made from."""
AHEAD = 2
"""Pieces made at once: the one that is heard, and the next."""


def wav_head(rate: int, size: int = ENDLESS) -> bytes:
    """What stands before 16-bit samples of one channel to make them a WAV file. `size`: their bytes, where known."""
    whole = ENDLESS if size == ENDLESS else size + 36
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", whole, b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16,
                       b"data", size)


def begun(sound: bytes, rate: int) -> bytes:
    """The sound from just before it is first heard: voices often begin with some tenths of a second of nothing."""
    samples = array.array("h", sound[:len(sound) // 2 * 2])
    loudest = max(map(abs, samples), default=0)
    if loudest < FAINT:
        return sound
    first = next(at for at, sample in enumerate(samples) if abs(sample) > loudest / 10)
    return sound[max(0, first - rate // 50) * 2:]


def as_clip(recording: bytes) -> bytes:
    """A wav file as a voice is best made from it: brought up to the loudness of others where it is quieter, for the
    voice would be as faint, and with a little quiet at its end, or each sentence begins with that quiet instead. What
    can't be read as 16-bit samples stays as it is."""
    try:
        with wave.open(io.BytesIO(recording)) as file:
            kind, samples = file.getparams(), array.array("h", file.readframes(file.getnframes()))
    except (wave.Error, EOFError, ValueError):
        return recording
    loudest = max(map(abs, samples), default=0)
    if kind.sampwidth != 2 or not loudest:
        return recording
    louder, quiet = max(1.0, LOUD / loudest), bytes(int(kind.framerate * QUIET_S) * kind.nchannels * 2)
    made = io.BytesIO()
    with wave.open(made, "wb") as file:
        file.setparams(kind)
        file.writeframes(array.array("h", (round(sample * louder) for sample in samples)).tobytes() + quiet)
    return made.getvalue()


class Making:
    """The sound of a piece, made from now on, whenever somebody listens."""

    def __init__(self, piece: Callable[[], AsyncIterator[bytes]]) -> None:
        self._sound: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.task = asyncio.create_task(self._make(piece))

    async def _make(self, piece: Callable[[], AsyncIterator[bytes]]) -> None:
        try:
            async for chunk in piece():
                self._sound.put_nowait(chunk)
        finally:
            self._sound.put_nowait(None)

    async def sound(self) -> AsyncIterator[bytes]:
        while (chunk := await self._sound.get()) is not None:
            yield chunk

    def forget(self) -> None:
        """Nobody wants it any more, nor what went wrong with it."""
        self.task.cancel()
        self.task.add_done_callback(lambda task: task.cancelled() or task.exception())


async def ahead(pieces: Iterable[Callable[[], AsyncIterator[bytes]]]) -> AsyncIterator[AsyncIterator[bytes]]:
    """The sound of each piece, one after the other. The next piece is made while one is heard, so that there is no gap
    between them. When the listener leaves, no more is made."""
    left, making = deque(pieces), deque[Making]()
    try:
        while left or making:
            while left and len(making) < AHEAD:
                making.append(Making(left.popleft()))
            yield making[0].sound()
            await making[0].task  # raises what went wrong
            making.popleft()
    finally:
        for one in making:
            one.task.cancel()
        await asyncio.gather(*(one.task for one in making), return_exceptions=True)


async def in_order(pieces: Iterable[Callable[[], AsyncIterator[bytes]]]) -> AsyncIterator[bytes]:
    """The same as one sound."""
    async with aclosing(ahead(pieces)) as sounds:  # type: ignore[type-var]
        async for sound in sounds:
            async for chunk in sound:
                yield chunk
