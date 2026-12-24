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


def loud_enough(recording: bytes) -> bytes:
    """A wav file brought up to the loudness of others where it is quieter: a voice made from a faint recording is
    as faint. What can't be read as 16-bit samples stays as it is."""
    try:
        with wave.open(io.BytesIO(recording)) as file:
            kind, samples = file.getparams(), array.array("h", file.readframes(file.getnframes()))
    except (wave.Error, EOFError, ValueError):
        return recording
    loudest = max(map(abs, samples), default=0)
    if kind.sampwidth != 2 or not 0 < loudest < LOUD:
        return recording
    made = io.BytesIO()
    with wave.open(made, "wb") as file:
        file.setparams(kind)
        file.writeframes(array.array("h", (round(sample * LOUD / loudest) for sample in samples)).tobytes())
    return made.getvalue()


async def ahead(pieces: Iterable[Callable[[], AsyncIterator[bytes]]]) -> AsyncIterator[AsyncIterator[bytes]]:
    """The sound of each piece, one after the other. The next piece is made while one is heard, so that there is no gap
    between them. When the listener leaves, no more is made."""
    left, making = deque(pieces), deque[tuple[asyncio.Task[None], asyncio.Queue[bytes | None]]]()

    async def make(piece: Callable[[], AsyncIterator[bytes]], into: asyncio.Queue[bytes | None]) -> None:
        try:
            async for chunk in piece():
                into.put_nowait(chunk)
        finally:
            into.put_nowait(None)

    async def made(into: asyncio.Queue[bytes | None]) -> AsyncIterator[bytes]:
        while (chunk := await into.get()) is not None:
            yield chunk

    try:
        while left or making:
            while left and len(making) < AHEAD:
                into: asyncio.Queue[bytes | None] = asyncio.Queue()
                making.append((asyncio.create_task(make(left.popleft(), into)), into))
            task, sound = making[0]
            yield made(sound)
            await task  # raises what went wrong
            making.popleft()
    finally:
        for task, _ in making:
            task.cancel()
        await asyncio.gather(*(task for task, _ in making), return_exceptions=True)


async def in_order(pieces: Iterable[Callable[[], AsyncIterator[bytes]]]) -> AsyncIterator[bytes]:
    """The same as one sound."""
    async with aclosing(ahead(pieces)) as sounds:  # type: ignore[type-var]
        async for sound in sounds:
            async for chunk in sound:
                yield chunk
