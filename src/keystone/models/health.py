"""Whether a model server answers. One that refuses connections fails a question within seconds; one that takes them
and never answers would keep every new question waiting for its timeout, so a server that has answered nothing for a
while is known to be down before a question starts."""

from __future__ import annotations

import logging
from time import monotonic

import httpx

log = logging.getLogger("keystone.models")

PROBE_TIMEOUT_S = 10.0
FRESH_S = 15.0
"""How long an answer holds, whoever asks: people who look at once ask the server once."""
DOWN_AFTER_S = 60.0


class Health:
    """One server, asked for its list of models at most every `FRESH_S` seconds."""

    def __init__(self, base_url: str) -> None:
        self.url = base_url.rstrip("/") + "/models"
        self._asked: float | None = None
        self._failing_since: float | None = None

    async def answers(self) -> bool:
        """Whether it answered when last asked; any answer will do, a refusal comes from a server that is up."""
        now = monotonic()
        if self._asked is None or now - self._asked >= FRESH_S:
            self._asked = now
            try:
                async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_S) as http:
                    ok = (await http.get(self.url)).status_code < 500
            except httpx.HTTPError:
                ok = False
            if ok != (self._failing_since is None):
                log.warning("the model server at %s %s", self.url, "answers again" if ok else "doesn't answer")
            self._failing_since = None if ok else self._failing_since or now
        return self._failing_since is None

    async def is_down(self) -> bool:
        """It has answered nothing for `DOWN_AFTER_S`: one failed look may be a restart or a slow moment."""
        return not await self.answers() and monotonic() - (self._failing_since or 0.0) >= DOWN_AFTER_S
