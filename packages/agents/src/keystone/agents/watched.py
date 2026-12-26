"""A research whose pages are opened where the person can watch (`research.watched`): in the browser of their computer,
one after the other. What a page says goes through the same reader and the same checks as a page that is fetched."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from keystone.computer import Computer, Computers
from keystone.core.addresses import host_of
from keystone.core.errors import KeystoneError
from keystone.core.run import RunContext
from keystone.tools.pages import Page, PageError, PageReader, page_text

log = logging.getLogger("keystone.agents")
PERSON_S = 180
"""How long a research waits for the person to get through a check for persons, and then for them to finish."""
MOST_ASKED = 2
"""Sites one research asks the person about."""
LOOK_S = 0.5


class Watched:
    def __init__(self, ctx: RunContext, plain: PageReader) -> None:
        self.ctx, self.plain, self.config = ctx, plain, plain.config
        self.asked: set[str] = set()
        self._one = asyncio.Lock()

    async def read(self, url: str) -> Page:
        """The page as the browser has it; as a plain fetch has it where there is no computer to use."""
        await self.plain.may_read(url)
        computers: Computers | None = self.ctx.service("computers")
        if computers is None or not self.ctx.features.browser:
            return await self.plain.read(url)
        async with self._one:
            try:
                computer = await computers.ready(self.ctx.principal, self.ctx.thread_id)
                found = await computer.ask("open", url=url, html=True)
            except KeystoneError as exc:
                log.info("a page of a research was not opened in the browser: %s", exc)
                return await self.plain.read(url)
            if found.get("captcha"):
                found = await self._let_through(computer, url)
        address = str(found["url"] or "")
        if not address.startswith(("http://", "https://")):  # a file, which the browser saves and doesn't show
            return await self.plain.read(url)
        await self.plain.may_read(address)
        if found.get("wrong"):
            raise PageError(f"{url}: {found['wrong']}")
        body = str(found.get("html") or "").encode()
        if len(body) > self.config.max_bytes:
            raise PageError(f"{url} is larger than {self.config.max_bytes:,} bytes")
        page = await asyncio.to_thread(page_text, body, address, "utf-8")
        if not page.passages:
            raise PageError(f"{url} has no readable text")
        return page

    async def _let_through(self, computer: Computer, url: str) -> dict[str, Any]:
        """The page once the person has got through what asks for a human there. They take the computer and give it
        back, or say no by giving it back without taking it."""
        site, refusal = host_of(url), PageError(f"{host_of(url)} lets only a person in")
        if self.ctx.alone or site in self.asked or len(self.asked) >= MOST_ASKED:
            raise refusal
        self.asked.add(site)
        turns, declined, end = computer.turns, computer.declined, time.monotonic() + PERSON_S
        self.ctx.emit("research.wants_person", url=url, site=site, wants="captcha", seconds=PERSON_S)
        while computer.turns < turns + 2:
            if computer.declined > declined or time.monotonic() > end + (PERSON_S if computer.hand == "person" else 0):
                raise refusal
            await asyncio.sleep(LOOK_S)
        found = await computer.ask("look", html=True)
        if found.get("captcha") or host_of(str(found["url"] or "")) != site:
            raise refusal
        return found
