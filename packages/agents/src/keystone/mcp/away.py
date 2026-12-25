"""MCP servers that don't answer when their tools are to be listed. That stops nobody: agents work without those tools,
or with the ones accepted in the lock file, and the server is asked again in the background a while later."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Hashable

from keystone.core.errors import ConfigError
from keystone.core.http import apart, refused_with, root_errors
from keystone.mcp.config import McpServerConfig

log = logging.getLogger("keystone.mcp")

AGAIN_S = 60.0
"""A server that was away is not asked again before."""


class AwayError(ConfigError):
    """A server didn't list its tools."""

    code = "mcp.away"


def away(server: str, config: McpServerConfig, exc: Exception) -> AwayError:
    """Whoever asked a question may read it, so what names an address or a path goes to the log."""
    log.warning("the MCP server '%s' (%s) didn't list its tools: %s", server, config.command or config.url,
                "; ".join(f"{type(e).__name__}: {e}" for e in root_errors(exc)))
    fix = ("start its `command` by hand with the same `args`: it gets only the variables under `env`, and may need a "
           "longer `timeout` when it is downloaded first") if config.command else "see that it runs"
    return AwayError(f"the MCP server '{server}' didn't list its tools ({refused_with(exc)})", fix=fix)


class Away:
    """Which are away, by what was asked of them."""

    def __init__(self) -> None:
        self.errors: dict[Hashable, AwayError] = {}
        self._asked: dict[Hashable, float] = {}
        self._asking: set[asyncio.Task[None]] = set()
        self._back = False

    def note(self, key: Hashable, error: AwayError) -> None:
        self.errors[key], self._asked[key] = error, time.monotonic()

    def returned(self, key: Hashable) -> None:
        self._asked.pop(key, None)
        self._back |= self.errors.pop(key, None) is not None

    def any_back(self) -> bool:
        """Whether one that was away has returned since this was last asked."""
        back, self._back = self._back, False
        return back

    def ask_again(self, key: Hashable, listing: Callable[[], Awaitable[None]]) -> None:
        """List the tools of one that is away, if it is time to. No question waits for it: the server may hang."""
        if key not in self.errors or time.monotonic() - self._asked[key] < AGAIN_S:
            return
        self._asked[key] = time.monotonic()

        async def ask() -> None:
            try:
                await listing()
            except AwayError as exc:
                self.note(key, exc)
            except ConfigError as exc:
                log.warning("%s", exc)

        task = asyncio.create_task(ask(), context=apart())
        self._asking.add(task)
        task.add_done_callback(self._asking.discard)
