"""What the service and its tools share."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from keystone.core.errors import KeystoneError
from keystone.core.run import RunContext
from keystone.core.state import ASKED_BY_AGENT

OPENED = "opened_thread"
"""The service that holds the note of a chat an agent opened (`Placed`)."""


@dataclass(frozen=True)
class Worker:
    """Who may be given a chat of its own: an agent of the project, or one that the person made."""

    name: str
    """As the person and the agent that asks call it."""
    agent: str
    """The project's agent that does the work."""
    depth: str | None = None
    """How deep it works where nobody says."""
    begins: Callable[[str], Awaitable[None]] | None = None
    """Called with the new chat (its stored thread) before the work begins there."""


class ChannelError(KeystoneError):
    code = "channel.refused"


def opened_by_agent(ctx: RunContext) -> bool:
    return ctx.service(OPENED) is not None or bool(ctx.service(ASKED_BY_AGENT))
