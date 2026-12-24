"""How every model call is made, whoever makes it (an agent, the router, the coding agent): it waits its turn, a failure
that may be over a moment later is asked again, and one that isn't is said plainly. A call waits for its next try
outside the queue, so it holds no place meanwhile."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, TypeVar

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage

from keystone.core.http import pause
from keystone.core.run import RunContext
from keystone.models.config import Priority
from keystone.models.failures import ReplyCutError, check_whole, context_full, named, retry_after, tries_left
from keystone.models.queue import ModelQueue

log = logging.getLogger("keystone.models")
T = TypeVar("T")

LONGEST_WAIT_S = 30.0
"""Between two tries, whatever the server asks for."""
WORTH_SAYING_S = 2.0
"""A wait in the queue that the person is told of."""
WINDOW_USED = 0.99
"""A reply cut off when prompt and reply had used this much of the window was cut off by the window."""


@dataclass(frozen=True)
class ModelCalls:
    """The way to one model: its server's queue (None: no queue), how often a failed call is asked again, and how much
    the model reads and writes at once (`window`)."""

    queue: ModelQueue | None = None
    retries: int = 2
    priority: Priority = "interactive"
    backoff: float = 1.0
    window: Callable[[], int] | None = None

    async def ask(self, call: Callable[[], Awaitable[T]], ctx: RunContext | None = None, person: str = "anonymous"
                  ) -> T:
        """What `call` returns: a message, or an agent step's response. `person`: who waits, outside a run."""
        person = ctx.principal.user_id if ctx is not None else person
        priority = self.priority if ctx is None else ctx.service("priority", self.priority)
        tried = 0
        while True:
            try:
                async with self.queue.slot(person, priority) if self.queue else nullcontext(0.0) as waited:
                    if waited > WORTH_SAYING_S and ctx is not None:
                        ctx.emit("model.waited", seconds=round(waited, 1))
                    reply = await call()
                for message in _messages(reply):
                    check_whole(message)
                return reply
            except Exception as exc:
                tried += 1
                if tries_left(exc, tried, self.retries):
                    log.warning("a model call failed (%s: %s): asked again", type(exc).__name__, exc)
                    await asyncio.sleep(self._pause(exc, tried))
                    continue
                known = context_full() if await self._window_used(exc) else named(exc)
                if known is exc:
                    raise
                log.warning("a model call failed for good (%s: %s)", type(exc).__name__, exc)
                raise known from exc

    async def _window_used(self, exc: Exception) -> bool:
        """Whether a reply was cut off by the end of the window. Servers of open models say of that only that it was
        cut, as they do at `max_tokens`."""
        if self.window is None or not isinstance(exc, ReplyCutError) or not exc.used:
            return False
        return exc.used >= WINDOW_USED * await asyncio.to_thread(self.window)  # it may be asked of a slow server

    def _pause(self, exc: Exception, tried: int) -> float:
        return min(LONGEST_WAIT_S, max(retry_after(exc) or 0.0, pause(self.backoff, tried)))


def _messages(reply: Any) -> list[AIMessage]:
    listed = reply.result if isinstance(reply, ModelResponse) else [reply]
    return [m for m in listed if isinstance(m, AIMessage)]


class ModelCallMiddleware(AgentMiddleware):
    """An agent's model calls, made through `ModelCalls`. It goes last, so that only the call itself waits and is
    repeated, never the work around it."""

    def __init__(self, calls: ModelCalls) -> None:
        super().__init__()
        self.calls = calls

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return handler(request)

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        context = request.runtime.context if request.runtime else None
        return await self.calls.ask(lambda: handler(request), context if isinstance(context, RunContext) else None)
