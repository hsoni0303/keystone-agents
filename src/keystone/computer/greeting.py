"""The name inside a TLS greeting. Whoever asks for a way to one site may greet another on the same machines: large
networks serve many customers from one address."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

LONGEST = 65_536
_HANDSHAKE, _HELLO, _SERVER_NAME = 0x16, 0x01, 0
_VERSION_AND_RANDOM = 34


class NoGreetingError(ValueError):
    """What came first is no TLS greeting."""


async def greeting(reader: asyncio.StreamReader) -> tuple[bytes, str | None]:
    """What a client sends first, as it came, and the site it names there."""
    raw, said = b"", b""
    while len(said) < 4 or len(said) < 4 + int.from_bytes(said[1:4], "big"):
        head = await reader.readexactly(5)
        if head[0] != _HANDSHAKE or len(raw) > LONGEST:
            raise NoGreetingError("no TLS greeting")
        part = await reader.readexactly(int.from_bytes(head[3:5], "big"))
        raw, said = raw + head + part, said + part
        if said[:1] != bytes([_HELLO]):
            raise NoGreetingError("no TLS greeting")
    return raw, _name(said[4:4 + int.from_bytes(said[1:4], "big")])


def _name(hello: bytes) -> str | None:
    rest = hello[_VERSION_AND_RANDOM:]
    for size in (1, 2, 1):  # the session, the ciphers, the compressions
        _, rest = _cut(rest, size)
    extensions, _ = _cut(rest, 2)
    names = [body for kind, body in _parts(extensions) if kind == _SERVER_NAME]
    if len(names) > 1:
        raise NoGreetingError("two names in one greeting")
    for body in names:
        listed, _ = _cut(body, 2)
        name, _ = _cut(listed[1:], 2)
        return name.decode("ascii").lower().rstrip(".")
    return None


def _parts(extensions: bytes) -> Iterator[tuple[int, bytes]]:
    while extensions:
        kind = int.from_bytes(extensions[:2], "big")
        body, extensions = _cut(extensions[2:], 2)
        yield kind, body


def _cut(data: bytes, size: int) -> tuple[bytes, bytes]:
    """What a length of `size` bytes in front announces, and the rest."""
    end = size + int.from_bytes(data[:size], "big")
    if len(data) < end:
        raise NoGreetingError("the greeting is cut")
    return data[size:end], data[end:]
