"""One MCP session per server for a whole question. Opened per call, each read would pay for a handshake, an event
stream and the tool list (which the client reads to check the answer) before the read itself. Here the reads of a
question go over one session per connection: the same server, scopes and person. It is opened at the first read, shared
by the whole team and closed when the question ends. A server that is a program has all of a question's calls in one
session, for what it remembers from one call to the next is gone when it ends."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from langchain_core.tools import ToolException

from keystone.core.http import trace_headers
from keystone.core.run import RunContext

SERVICE = "mcp_sessions"
_TERMINATED = 32600
"""The code the MCP client gives a call whose session the server no longer knows."""


class LostSessionError(Exception):
    """The session ended under a call: whether the server did anything with the call isn't known."""


class Session:
    """A session held open by a task of its own, since the task that opened one must also close it."""

    _held: set[asyncio.Task[None]] = set()

    def __init__(self, connection: dict[str, Any]) -> None:
        self._connection = connection
        self._over = asyncio.Event()
        self._ready: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._hold())
        self._held.add(self._task)
        self._task.add_done_callback(self._ended)

    async def _hold(self) -> None:
        from langchain_mcp_adapters.sessions import create_session

        async with create_session(self._connection) as session:  # type: ignore[arg-type]
            await session.initialize()
            if not self._ready.done():
                self._ready.set_result(session)
            await self._over.wait()

    def _ended(self, task: asyncio.Task[None]) -> None:
        self._held.discard(task)
        failed = None if task.cancelled() else task.exception()
        if not self._ready.done():
            self._ready.set_exception(LostSessionError(str(failed or "the session was closed")))
            self._ready.exception()  # nobody may be waiting for it any more

    @property
    def lost(self) -> bool:
        return self._over.is_set() or self._task.done()

    async def call(self, name: str, args: dict[str, Any], trace: dict[str, str] | None = None) -> Any:
        from anyio import BrokenResourceError, ClosedResourceError
        from mcp import McpError
        from mcp.types import CONNECTION_CLOSED

        session = await asyncio.shield(self._ready)
        asked = asyncio.ensure_future(session.call_tool(name, args, meta=trace or None))
        try:
            await asyncio.wait({asked, self._task}, return_when=asyncio.FIRST_COMPLETED)
            if not asked.done():  # the client ends a session without telling the calls still waiting on it
                raise LostSessionError("the session ended")
            return asked.result()
        except McpError as exc:
            if exc.error.code not in (CONNECTION_CLOSED, _TERMINATED):
                raise
            raise LostSessionError(str(exc)) from exc
        except (BrokenResourceError, ClosedResourceError) as exc:
            raise LostSessionError(type(exc).__name__) from exc
        finally:
            asked.cancel()

    def close(self) -> None:
        self._over.set()


class Sessions:
    """A question's open sessions, one per connection, on the event loop it runs on."""

    def __init__(self) -> None:
        self._open: dict[str, Session] = {}
        self._loop = asyncio.get_running_loop()
        self._closed = False

    def get(self, connection: dict[str, Any]) -> Session | None:
        """The session for this connection, opened if need be; None once the question is over or on another loop."""
        if self._closed or asyncio.get_running_loop() is not self._loop:
            return None
        key = json.dumps(connection, sort_keys=True, default=str)
        found = self._open.get(key)
        if found is None or found.lost:
            found = self._open[key] = Session(connection)
        return found

    def drop(self, session: Session) -> None:
        session.close()
        self._open = {k: s for k, s in self._open.items() if s is not session}

    def close(self) -> None:
        self._closed = True
        for session in self._open.values():
            session.close()
        self._open.clear()


@contextmanager
def sessions_for(ctx: RunContext) -> Iterator[None]:
    """The question's reads share their sessions meanwhile; they are closed after, however it ended."""
    held = ctx.services[SERVICE] = Sessions()
    try:
        yield
    finally:
        held.close()


def over_shared(connection: dict[str, Any], ctx_of: Callable[[Any], RunContext], reads: set[str], *,
                trace: bool = False) -> Any:
    """An interceptor that sends the calls of `reads` over the question's session. Everything else goes over a session
    of its own, and so does a read whose session was lost: one failing request ends the session for all calls on it,
    and going again apart keeps it from failing the others twice. `trace`: the running trace goes with each call, in its
    `_meta` as MCP has it, or in the headers of a session of its own, where the adapter leaves no other place.

    To a program everything goes over the question's session. A call it ended under is made again only if it reads."""
    program = "command" in connection

    async def send(request: Any, handler: Any) -> Any:
        traced = trace_headers() if trace else {}

        async def apart() -> Any:
            return await handler(request.override(headers={**(request.headers or {}), **traced}) if traced else request)

        held: Sessions | None = ctx_of(request.runtime).service(SERVICE) if request.runtime is not None else None
        if held is None or not (program or request.name in reads):
            return await apart()
        session = held.get(connection if program else
                           {**connection, "headers": {**connection["headers"], **(request.headers or {})}})
        if session is None:
            return await apart()
        try:
            return await session.call(request.name, request.args, traced)
        except LostSessionError as exc:
            held.drop(session)
            if request.name not in reads:
                raise ToolException("the program ended during the call, so it may or may not have been done") from exc
            return await apart()

    return send
