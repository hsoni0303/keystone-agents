"""LangChain passes every model and tool call through LangSmith's `traceable` once for each middleware, and that hands
the call to another thread and back, twice each time, also while nothing is traced. It costs time, and calls that a
model made in one message begin in a random order."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import Context
from typing import Any


async def _in_place(otherwise: Callable[..., Awaitable[Any]], ctx: Context, func: Callable[..., Any], /,
                    *args: Any, **kwargs: Any) -> Any:
    from langsmith.utils import tracing_is_enabled

    if ctx.run(tracing_is_enabled):  # then there is something to write, and it may block
        return await otherwise(ctx, func, *args, **kwargs)
    return ctx.run(func, *args, **kwargs)


def without_detours() -> None:
    """While LangSmith traces nothing, its bookkeeping stays on this thread. What a project set there itself stays."""
    from langsmith import set_runtime_overrides
    from langsmith._runtime_overrides import get_runtime_overrides

    if get_runtime_overrides().aio_to_thread is None:
        set_runtime_overrides(aio_to_thread=_in_place)
