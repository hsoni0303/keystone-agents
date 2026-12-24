"""How a person and a chat are called in traces and logs."""

from __future__ import annotations

import hashlib

from keystone.core.principal import public_thread
from keystone.core.run import RunContext
from keystone.observability.config import ObservabilityConfig


class Naming:
    """Codes that stay the same and lead back to nobody, or the ids as they are."""

    def __init__(self, config: ObservabilityConfig) -> None:
        self._salt = config.salt.get_secret_value() if config.salt else ""
        self._clear = config.ids == "clear"

    def person(self, ctx: RunContext) -> str:
        return ctx.principal.user_id if self._clear else ctx.principal.hashed_id(self._salt)

    def chat(self, ctx: RunContext) -> str:
        thread = ctx.thread_id or ctx.run_id
        return public_thread(thread) if self._clear else hashlib.sha256(
            f"{self._salt}:{thread}".encode()).hexdigest()[:16]
