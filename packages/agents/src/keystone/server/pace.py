"""How many requests a person may send (`server.limits.requests_per_minute`), counted once they are signed in."""

from __future__ import annotations

import logging
import math

from keystone.core.principal import Principal
from keystone.server.errors import Refused
from keystone.storage import PaceStore, StorageError

log = logging.getLogger("keystone.server")


class Pace:
    def __init__(self, per_minute: int | None, store: PaceStore) -> None:
        self.per_minute = per_minute
        self.store = store

    async def ask(self, person: Principal) -> None:
        """Count a request of theirs; refused when it is one too many. While the count can't be kept, nobody is."""
        if self.per_minute is None:
            return
        try:
            wait = await self.store.ask(person.hashed_id(), self.per_minute)
        except StorageError as exc:
            log.warning("requests are not counted: %s", exc)
            return
        if wait:
            raise Refused(429, "request.too_many", f"you may send {self.per_minute:,} requests a minute",
                          fix="wait, and send it again", retry_after=math.ceil(wait), most=self.per_minute)
