"""The WebSocket of a call. Sound is binary both ways, 16-bit samples of one channel; all else is JSON in text."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from keystone.voice.calls.activity import RATE

START_WITHIN_S = 10.0
"""Who connects says by then which call it is, or is let go."""
MOST_BYTES = 64_000
"""One message: two seconds of sound."""
NOTHING_S = 0.5
FASTER_S = 5.0
"""Sound may come so much sooner than it can have been spoken: what a bad network held back."""

NORMAL, REFUSED, TOO_BIG = 1000, 1008, 1009


class OverError(Exception):
    """The line is closed, or is closed for this."""

    def __init__(self, code: int = NORMAL) -> None:
        super().__init__(code)
        self.code = code


class SocketLine:
    """`voice.Line` on a WebSocket. The client's messages: `{"type": "start", "ticket"}` first, then sound, and
    `{"type": "hush"}` and `{"type": "end"}` for its buttons."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.code = NORMAL
        """What the line is closed with."""
        self._next: asyncio.Task[Any] | None = None

    async def ticket(self) -> str:
        """The first message; it stands there and not in the address, which logs keep."""
        try:
            async with asyncio.timeout(START_WITHIN_S):
                said = _read(await self._message())
        except TimeoutError:
            raise OverError(REFUSED) from None
        ticket = said.get("ticket") if isinstance(said, dict) and said.get("type") == "start" else None
        if not isinstance(ticket, str):
            raise OverError(REFUSED)
        return ticket

    async def sound(self) -> AsyncIterator[bytes | Literal["hush"] | None]:
        began, heard = time.monotonic(), 0
        while True:
            self._next = self._next or asyncio.create_task(self._message())
            if not (await asyncio.wait([self._next], timeout=NOTHING_S))[0]:
                yield None
                continue
            message, self._next = self._next, None
            try:
                said = _read(message.result())
            except OverError as exc:
                self.code = exc.code
                return
            if isinstance(said, bytes):
                heard += len(said)
                if heard / (2 * RATE) > time.monotonic() - began + FASTER_S:
                    self.code = REFUSED
                    return
                yield said
            elif said.get("type") == "end":
                return
            elif said.get("type") == "hush":
                yield "hush"

    async def play(self, sound: bytes) -> None:
        await self._send(self.ws.send_bytes, sound)

    async def hush(self) -> None:
        await self.show("hush")

    async def show(self, what: str, **facts: Any) -> None:
        await self._send(self.ws.send_text, json.dumps({"type": what, **facts}, ensure_ascii=False))

    async def close(self) -> None:
        if self._next is not None:
            self._next.cancel()
        if WebSocketState.DISCONNECTED not in (self.ws.client_state, self.ws.application_state):
            await self._send(self.ws.close, self.code)

    async def _message(self) -> dict[str, Any]:
        message = dict(await self.ws.receive())
        if message["type"] == "websocket.disconnect":
            raise OverError
        return message

    async def _send(self, send: Callable[[Any], Awaitable[None]], what: Any) -> None:
        """What can't be sent any more is let go: that they left is found where their sound is read."""
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await send(what)


def _read(message: dict[str, Any]) -> bytes | dict[str, Any]:
    """Sound, or what a text says."""
    sound, text = message.get("bytes"), message.get("text")
    if len(sound if sound is not None else text or "") > MOST_BYTES:
        raise OverError(TOO_BIG)
    if sound is not None:
        return bytes(sound)
    try:
        said = json.loads(text or "")
    except ValueError:
        said = None
    return said if isinstance(said, dict) else {}
