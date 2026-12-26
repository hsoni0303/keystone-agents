"""Many connections over one pair of pipes: how the computer reaches keystone's proxy where the two can't share a
socket, as when the containers run in a virtual machine (Docker on a Mac). It uses nothing of keystone, as the computer
has only this file; keystone runs the same one at its end."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Awaitable, Callable

HEAD = struct.Struct(">IBI")
OPEN, DATA, TAKEN, END = range(4)
PIECE = 65_536
WINDOW = 1_048_576
"""How much of one connection may be on its way: a slow one then holds up no other, and fills no memory."""


class _Way:
    def __init__(self) -> None:
        self.came: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.room, self.more = WINDOW, asyncio.Event()


class Link:
    """One end. `opened` is given each connection that the other end began."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 opened: Callable[[int], Awaitable[None]] | None = None) -> None:
        self._in, self._out, self._opened = reader, writer, opened
        self._ways: dict[int, _Way] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._last = 0

    async def run(self) -> None:
        """Pass on what comes, until the pipe ends."""
        try:
            while True:
                id, kind, size = HEAD.unpack(await self._in.readexactly(HEAD.size))
                data = await self._in.readexactly(size) if kind == DATA else b""
                if kind == OPEN and self._opened is not None:
                    self._ways[id] = _Way()
                    self._later(self._opened(id))
                elif (way := self._ways.get(id)) is None:
                    continue
                elif kind == TAKEN:
                    way.room += size
                    way.more.set()
                else:
                    way.came.put_nowait(data if kind == DATA else None)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            for task in self._tasks:
                task.cancel()

    async def begin(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Carry a connection that begins at this end."""
        self._last += 1
        self._ways[self._last] = _Way()
        self._say(self._last, OPEN)
        await self.carry(self._last, reader, writer)

    async def carry(self, id: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await asyncio.gather(self._send(id, reader), self._take(id, writer))
        finally:
            self._ways.pop(id, None)
            writer.close()

    async def _send(self, id: int, reader: asyncio.StreamReader) -> None:
        way = self._ways[id]
        try:
            while data := await reader.read(PIECE):
                while way.room < len(data):
                    way.more.clear()
                    await way.more.wait()
                way.room -= len(data)
                self._say(id, DATA, data)
                await self._out.drain()
        except ConnectionError:
            pass
        self._say(id, END)

    async def _take(self, id: int, writer: asyncio.StreamWriter) -> None:
        way = self._ways[id]
        while (data := await way.came.get()) is not None:
            try:
                writer.write(data)
                await writer.drain()
            except ConnectionError:
                pass
            self._say(id, TAKEN, size=len(data))
        writer.close()

    def _say(self, id: int, kind: int, data: bytes = b"", *, size: int | None = None) -> None:
        self._out.write(HEAD.pack(id, kind, len(data) if size is None else size) + data)

    def _later(self, work: Awaitable[None]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
