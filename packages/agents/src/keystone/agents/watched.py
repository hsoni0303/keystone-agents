"""Pages opened in the browser of the person's computer: all of a research that they want to watch
(`research.watched`), one after the other, or only those that a plain fetch doesn't get (`needed`, and `fetch_page`).
What a page says goes through the same reader and the same checks as a page that is fetched."""

from __future__ import annotations

import asyncio
import logging
import time
from copy import copy
from datetime import UTC, datetime
from typing import Any

from keystone.computer import Computer, Computers
from keystone.computer.computers import Wanted
from keystone.core.addresses import host_of, shut_sites
from keystone.core.errors import KeystoneError
from keystone.core.run import RunContext
from keystone.tools.pages import Page, PageError, PageReader, page_tables, page_text

log = logging.getLogger("keystone.agents")
PERSON_S = 180
"""How long a research waits for the person to take the computer at a check for persons, and then for them to finish."""
NEEDED_S = 90
"""How long it waits for them to take it where the browser only helps out: there are other pages."""
MOST_ASKED = 2
"""Sites the person is asked about for one question."""
LOOK_S = 0.5
PLAIN_S = 8
"""How long a plain fetch may take before the browser tries, where there is one: some sites let it wait for ever."""
BROWSER_S = 30
"""How long the browser may take over one page: then it goes on without it."""


def _only_a_person(site: str) -> PageError:
    return PageError(f"{site} lets only a person in")


class Watched:
    opens_browser = True

    def __init__(self, ctx: RunContext, plain: PageReader, *, needed: bool = False) -> None:
        self.ctx, self.plain, self.config, self.needed = ctx, plain, plain.config, needed
        self.quick = copy(plain)
        """The plain reader, which the browser relieves soon."""
        self.quick.config = plain.config.model_copy(update={"timeout": min(plain.config.timeout, PLAIN_S)})
        self.asked: set[str] = set()
        self.shut = shut_sites(ctx)
        self._one = asyncio.Lock()

    async def read(self, url: str, *, tables: bool = False) -> Page:
        computers: Computers | None = self.ctx.service("computers")
        if computers is None or not self.ctx.features.browser:
            return await self.plain.read(url, tables=tables)
        if not self.needed:
            return await self._in_browser(computers, url, tables)
        page, refused = None, None
        try:
            page = await self.quick.read(url, tables=tables)
        except PageError as exc:
            if not exc.in_browser:
                raise
            refused = exc
        if page is not None and (tables or not page.thin):
            return page
        try:
            return await self._in_browser(computers, url, tables)
        except PageError as exc:
            if page is not None:
                return page
            raise exc from refused

    async def _in_browser(self, computers: Computers, url: str, tables: bool) -> Page:
        """The page as the browser has it; as a plain fetch has it where the computer doesn't start."""
        await self.plain.may_read(url)
        async with self._one:
            if host_of(url) in self.shut:
                raise _only_a_person(host_of(url))
            await self.plain.turn(url)
            try:
                computer = await computers.ready(self.ctx.principal, self.ctx.thread_id)
                async with asyncio.timeout(BROWSER_S):
                    found = await computer.desk(self.ctx.thread_id).ask("open", url=url, html=True)
            except TimeoutError:
                raise PageError(f"{url} did not open in the browser within {BROWSER_S} seconds") from None
            except KeystoneError as exc:
                log.info("a page was not opened in the browser: %s", exc)
                return await self.plain.read(url, tables=tables)
            if found.get("shut"):
                self.shut.add(host_of(url))
                raise PageError(f"{host_of(url)} lets nobody in from here")
            if found.get("captcha"):
                found = await self._let_through(computer, url)
        address = str(found["url"] or "")
        if not address.startswith(("http://", "https://")):  # a file, which the browser saves and doesn't show
            return await self.plain.read(url, tables=tables)
        await self.plain.may_read(address)
        if found.get("wrong"):
            raise PageError(f"{url}: {found['wrong']}")
        body = str(found.get("html") or "").encode()
        if len(body) > self.config.max_bytes:
            raise PageError(f"{url} is larger than {self.config.max_bytes:,} bytes")
        page = await asyncio.to_thread(page_tables if tables else page_text, body, address, "utf-8")
        if not (page.tables if tables else page.passages):
            raise PageError(f"{url} has no {'tables' if tables else 'readable text'}")
        return page

    async def _let_through(self, computer: Computer, url: str) -> dict[str, Any]:
        """The page once the person has got through what asks for a human there. They take the computer and give it
        back, or say no by giving it back without taking it. A site is asked about once: when nobody gets through, its
        other pages aren't opened any more."""
        site, seconds = host_of(url), NEEDED_S if self.needed else PERSON_S
        if self.ctx.alone or site in self.asked or len(self.asked) >= MOST_ASKED:
            self.shut.add(site)
            raise _only_a_person(site)
        self.asked.add(site)
        turns, declined, end = computer.turns, computer.declined, time.monotonic() + seconds
        computer.wanted[self.ctx.thread_id] = Wanted(site, self.ctx.thread_id, datetime.now(UTC))
        self.ctx.emit("research.wants_person", url=url, site=site, wants="captcha", seconds=seconds)
        through = False
        try:
            while computer.turns < turns + 2:
                late = time.monotonic() > end + (PERSON_S if computer.hand == "person" else 0)
                if computer.declined > declined or late:
                    raise _only_a_person(site)
                await asyncio.sleep(LOOK_S)
            found = await computer.desk(self.ctx.thread_id).ask("look", html=True)
            through = not found.get("captcha") and host_of(str(found["url"] or "")) == site
            if not through:
                raise _only_a_person(site)
            return found
        finally:
            computer.wanted.pop(self.ctx.thread_id, None)
            if not through:
                self.shut.add(site)
            self.ctx.emit("research.person_over", site=site, through=through)
