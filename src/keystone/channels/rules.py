"""What the service and its tools share."""

from __future__ import annotations

from keystone.core.errors import KeystoneError
from keystone.core.run import RunContext
from keystone.core.state import ASKED_BY_AGENT

OPENED = "opened_thread"
"""The service that holds the note of a chat an agent opened (`Placed`)."""


class ChannelError(KeystoneError):
    code = "channel.refused"


def opened_by_agent(ctx: RunContext) -> bool:
    return ctx.service(OPENED) is not None or bool(ctx.service(ASKED_BY_AGENT))
