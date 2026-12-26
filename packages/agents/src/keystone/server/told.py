"""What a person is told, as a stream: a list that grows, looked at again and again."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Protocol

from ag_ui.encoder import EventEncoder
from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from keystone.core.events import Event
from keystone.server.paging import cursor, place
from keystone.server.run import as_custom
from keystone.storage.shared import Place

LOOK_S = 2.0
QUIET = 15
"""Looks without anything new before a comment keeps the stream open."""


class Told(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def at(self) -> datetime: ...


class Seen(BaseModel):
    ids: list[str] | None = None
    """None: all."""


async def _since[T: Told](last: Place, read: Callable[..., Awaitable[list[T]]]) -> list[T]:
    """All that came after a place, the oldest first, however many pages it is."""
    found: list[T] = []
    while page := await read(after=(found[-1].at, found[-1].id) if found else None):
        fresh = [one for one in page if (one.at, one.id) > last]
        found += fresh
        if len(fresh) < len(page):
            break
    return found[::-1]


def told_stream[T: Told](request: Request, after: str | None, read: Callable[..., Awaitable[list[T]]],
                         told: Callable[[list[T]], Awaitable[list[Event]]], now: Callable[[], datetime]
                         ) -> StreamingResponse:
    """What `read()` (the newest first) finds from `Last-Event-ID` or `after` on, or from now, each as the event that
    `told` makes of it."""
    since = request.headers.get("last-event-id") or after
    encoder, runs = EventEncoder(accept="text/event-stream"), request.app.state.runs

    async def lines(last: Place | None) -> AsyncIterator[str]:
        if last is None:
            newest = await read(limit=1)
            last = (newest[0].at, newest[0].id) if newest else (now(), "")
        quiet = 0
        while not runs.stopping:
            fresh = await _since(last, read)
            for one, event in zip(fresh, await told(fresh), strict=True):
                last = (one.at, one.id)
                yield f"id: {cursor(*last)}\n" + encoder.encode(as_custom(event))
            quiet = 0 if fresh else quiet + 1
            if quiet % QUIET == 1:
                yield ": keepalive\n\n"
            await asyncio.sleep(LOOK_S)

    return StreamingResponse(lines(place(since) if since else None), media_type=encoder.get_content_type())
