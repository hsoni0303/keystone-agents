"""Reading one web page: fetched through the address guard within size and time limits, then turned into clean text
(trafilatura, extra `[web]`) or into its tables. A PDF is read as an attached one is, in a process of its own. Nothing
here talks to a model; `fetch_page` in `keystone.tools.web` decides which addresses may be read and shows the
result."""

from __future__ import annotations

import asyncio
import re
import time
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
from pydantic import BaseModel, Field

from keystone.core.addresses import host_of, on_site
from keystone.core.errors import KeystoneError, require_extra
from keystone.core.http import client, read_within
from keystone.documents.config import PictureConfig, ReadLimits
from keystone.documents.model import DocumentError, Passage, Table
from keystone.documents.passages import passages
from keystone.documents.pictures import look_at_pages
from keystone.documents.showing import placed
from keystone.documents.tabular import MAX_COLUMNS, as_rows, is_figure
from keystone.documents.worker import read_file
from keystone.tools.config import FetchConfig
from keystone.tools.robots import Robots

HTML = ("text/html", "application/xhtml+xml")
PDF = ("application/pdf", "application/x-pdf")
UNNAMED = ("application/octet-stream", "binary/octet-stream")
"""What a server says that doesn't know what it sends: read when it is a PDF."""
MAX_TABLES, MAX_ROWS = 20, 500
"""Read from one page: its tables, and the rows of each."""
MAX_REDIRECTS = 5
MAX_ROBOTS = 500_000
MOST_SITES = 1_000
PDFS_AT_ONCE = 2
"""Each is read by a process of its own."""


REFUSES = (403, 503)
"""What sites answer that let only a browser in."""
THIN = 200
"""Characters: a page with less text than this may have more to show in a browser."""


class PageError(KeystoneError):
    code = "web.page_failed"
    in_browser = False
    """Whether a browser may well show the page."""


class NeedsBrowser(PageError):
    in_browser = True


class Page(BaseModel):
    url: str
    title: str | None = None
    published: str | None = None
    passages: list[str | Passage] = Field(default_factory=list, description="those of a PDF know their page")
    tables: list[Table] = Field(default_factory=list)
    pages: int | None = Field(default=None, description="how many a PDF has")
    notes: list[str] = Field(default_factory=list, description="what could not be read")
    pictures: list[int] = Field(default_factory=list, description="a PDF's pages with a picture nobody read")

    @property
    def thin(self) -> bool:
        return self.pages is None and sum(len(p if isinstance(p, str) else p.text) for p in self.passages) < THIN

    def held(self) -> list[Any]:
        """The passages as they are held."""
        return [p if isinstance(p, str) else p.model_dump(exclude_none=True) for p in self.passages]

    def lines(self) -> list[str]:
        """The passages as a model reads them, behind their place in a PDF."""
        return [p if isinstance(p, str) else placed(p.text, p.page, p.heading, pictures=self.pictures)
                for p in self.passages]


class PageReader:
    """Fetches public pages: every hop's address is checked, and a body over the size allowed is refused. What goes
    wrong is said of the address that was asked for: the one a site sends on to may say anything."""

    opens_browser = False
    """Whether a page that refuses a plain reader is opened in the person's browser."""

    def __init__(self, config: FetchConfig | None = None, transport: httpx.AsyncBaseTransport | None = None, *,
                 limits: ReadLimits | None = None) -> None:
        self.config = config or FetchConfig()
        self.transport = transport
        self.limits = limits or ReadLimits()
        """What reading one PDF may cost."""
        self._robots = Robots(self.config.user_agent, self._robots_of) if self.config.robots else None
        self._reading: asyncio.Semaphore | None = None
        self._next: dict[str, float] = {}
        """When the next page of a site may be read, by the clock of the machine."""

    async def turn(self, url: str) -> None:
        """Waits until it is this page's turn: those of one site are read one after the other, with a pause."""
        now, site = time.monotonic(), host_of(url)
        if len(self._next) > MOST_SITES:
            for old in [one for one, at in self._next.items() if at <= now]:
                del self._next[old]
        due = max(now, self._next.get(site, now))
        self._next[site] = due + self.config.pause
        await asyncio.sleep(due - now)

    async def read(self, url: str, *, tables: bool = False) -> Page:
        await self.turn(url)
        final, kind, body, encoding = await self._get(url)
        if body.startswith(b"%PDF-") or kind in PDF:
            return await self._pdf(url, final, body, tables)
        if kind in UNNAMED:
            raise PageError(f"{url} is a file of an unknown kind, not a web page or a PDF")
        if kind.startswith("text/plain"):
            return Page(url=final, passages=[*passages(body.decode(encoding or "utf-8", "replace"))])
        page = await asyncio.to_thread(page_tables if tables else page_text, body, final, encoding)
        if not (page.tables if tables else page.passages):
            raise NeedsBrowser(f"{url} has no {'tables' if tables else 'readable text'}",
                               fix="the page may need a browser to show its content: try another source")
        return page

    async def answers(self, url: str) -> None:
        """Whether the page is there: a `PageError` says why not."""
        await self._get(url)

    async def _pdf(self, url: str, final: str, body: bytes, tables: bool) -> Page:
        self._reading = self._reading or asyncio.Semaphore(PDFS_AT_ONCE)
        with TemporaryDirectory(prefix="keystone-") as folder:
            path = Path(folder) / "page.pdf"
            await asyncio.to_thread(path.write_bytes, body)
            try:
                async with self._reading:
                    found = await read_file(path, "pdf", self.limits)
            except DocumentError as exc:
                raise PageError(f"{url} is a PDF that was not read: {exc.message}", fix=exc.fix) from exc
            found = await look_at_pages(path, found, None, "", PictureConfig(), self.limits)
        if not (found.tables if tables else found.passages):
            other = f"it has {len(found.tables)} tables: ask for those" if found.tables else \
                f"it has {len(found.passages)} passages of text: ask for that" if found.passages else \
                "try another source"
            raise PageError("; ".join([f"{url} is a PDF without {'tables' if tables else 'text'}", *found.notes]),
                            fix=other)
        return Page(url=final, passages=list(found.passages), tables=found.tables, pages=found.pages, notes=found.notes,
                    pictures=found.pictures)

    async def _not_blocked(self, request: httpx.Request) -> None:
        """Runs before every request, those a redirect makes included."""
        await self.may_read(str(request.url))

    async def may_read(self, url: str) -> None:
        if on_site(url, self.config.blocked_sites):
            raise PageError(f"{host_of(url)} is a site that may not be read here")
        if self._robots is not None and not on_site(url, self.config.agreed_sites) \
                and not await self._robots.allow(url):
            raise PageError(f"{host_of(url)} does not let this page be read by programs (robots.txt)",
                            fix="don't try it another way: use another source, or give the person the address")

    async def _robots_of(self, url: str) -> tuple[int, str] | None:
        try:
            async with self._client([]) as http, http.stream("GET", url) as response:
                return response.status_code, (await read_within(response, MAX_ROBOTS) or b"").decode("utf-8", "replace")
        except (httpx.HTTPError, httpx.InvalidURL, KeystoneError):
            return None

    def _client(self, before: list[Any]) -> httpx.AsyncClient:
        return client(timeout=self.config.timeout, guard=True, allow_networks=self.config.allow_networks,
                      transport=self.transport, max_redirects=MAX_REDIRECTS, event_hooks={"request": before},
                      headers={"User-Agent": self.config.user_agent,
                               "Accept": "text/html, application/pdf;q=0.9, text/plain;q=0.8"})

    async def _get(self, url: str) -> tuple[str, str, bytes, str | None]:
        try:
            async with asyncio.timeout(self.config.timeout), self._client([self._not_blocked]) as http, \
                    http.stream("GET", url) as response:
                if response.status_code >= 400:
                    refused = NeedsBrowser if response.status_code in REFUSES else PageError
                    raise refused(f"{url} answered {response.status_code}")
                kind = response.headers.get("content-type", "text/html").split(";")[0].strip().lower()
                if kind not in (*HTML, *PDF, *UNNAMED, "text/plain"):
                    raise PageError(f"{url} is {re.sub(r'[^a-z0-9/+.-]', '', kind)[:60]}, not a web page "
                                    "or a PDF")
                limit = self.config.max_pdf_bytes if kind in (*PDF, *UNNAMED) else self.config.max_bytes
                body = await read_within(response, limit)
                if body is None:
                    raise PageError(f"{url} is larger than {limit:,} bytes")
                return str(response.url), kind, body, response.charset_encoding
        except TimeoutError as exc:
            raise NeedsBrowser(f"{url} took longer than {self.config.timeout:g} seconds") from exc
        except (httpx.ReadError, httpx.RemoteProtocolError) as exc:  # it hangs up on a plain reader
            raise NeedsBrowser(f"{url} could not be read ({type(exc).__name__})") from exc
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise PageError(f"{url} could not be read ({type(exc).__name__})") from exc


def _html(body: bytes, encoding: str | None) -> Any:
    lxml_html = require_extra("lxml.html", "web")
    try:
        parser = lxml_html.HTMLParser(encoding=encoding)
    except LookupError:
        parser = lxml_html.HTMLParser()
    try:
        return lxml_html.document_fromstring(body, parser=parser)
    except Exception as exc:  # lxml raises several unrelated types on empty or broken markup
        raise PageError("the page's markup can't be read") from exc


def _title(tree: Any) -> str | None:
    """The page's own title or none: one guessed from its text may be a motto."""
    said = tree.xpath("//meta[@property='og:title']/@content") + [_words(t) for t in tree.xpath("//head//title")]
    return next((one for text in said if (one := " ".join(text.split()))), None)


def page_text(body: bytes, url: str, encoding: str | None = None) -> Page:
    """The page's main text without menus, adverts and comments; links keep their targets."""
    trafilatura = require_extra("trafilatura", "web")
    tree = _html(body, encoding)
    title = _title(tree)
    for mark in tree.xpath("//sup[.//a[starts-with(@href, '#')]] | //*[contains(@class, 'editsection')]"):
        mark.drop_tree()  # footnote numbers and edit links
    found = trafilatura.bare_extraction(tree, url=url, with_metadata=True, include_comments=False,
                                        include_links=True, include_tables=True)
    if found is None:
        return Page(url=url, title=title)
    return Page(url=url, title=title, published=found.date, passages=[*passages(found.text or "")])


def _words(node: Any) -> str:
    return " ".join(" ".join(node.itertext()).split())


def _laid_out(node: Any) -> list[tuple[list[tuple[Any, str]], bool]]:
    """The lines of a table, every place with the cell that covers it, and whether a line is all headings."""
    rows = list(node.iter("tr"))
    places: list[dict[int, tuple[Any, str]]] = [{} for _ in rows]
    for r, row in enumerate(rows):
        c = 0
        for cell in row.iter("td", "th"):
            while c in places[r]:  # a cell further up reaches down to here
                c += 1
            there, down = (cell, _words(cell)), _span(cell, "rowspan") or len(rows)
            wide = min(_span(cell, "colspan") or 1, MAX_COLUMNS)
            for below in places[r:r + down]:
                below |= {at: there for at in range(c, c + wide) if at not in below}
            c += wide
    return [([line.get(c, (None, "")) for c in range(max(line, default=-1) + 1)], row.find("td") is None)
            for line, row in zip(places, rows, strict=True)]


def _once(line: list[tuple[Any, str]], seen: set[Any]) -> list[str]:
    """A name stands in every place its cell covers, a figure only in the first, or it would be counted twice."""
    said = []
    for cell, text in line:
        said.append("" if cell in seen and is_figure(text) else text)
        seen.add(cell)
    return said


def _span(cell: Any, name: str) -> int:
    said = str(cell.get(name) or "1").strip()
    return int(said) if said.isdecimal() else 1


def page_tables(body: bytes, url: str, encoding: str | None = None) -> Page:
    """The page's data tables as rows, numbers as numbers. Tables used for layout (no two rows of two cells) and
    tables around other tables are left out."""
    tree = _html(body, encoding)
    found: list[Table] = []
    for node in tree.iter("table"):
        if node.find(".//table") is not None or len(found) == MAX_TABLES:
            continue
        lines = [(line, head) for line, head in _laid_out(node) if any(text for _, text in line)]
        if len(lines) < 2 or max(len({cell for cell, _ in line}) for line, _ in lines) < 2:
            continue
        first = next((i for i, (line, _) in enumerate(lines) if len({cell for cell, _ in line}) > 1), 0)
        end = next((i for i, (_, head) in enumerate(lines[first + 1:], first + 1) if not head), len(lines))
        header = [" ".join(dict.fromkeys(filter(None, names))) for names in zip_longest(
            *([text for _, text in line] for line, _ in lines[first:end]))]
        seen: set[Any] = set()
        data = [_once(line, seen) for line, head in lines[end:] if not head]
        if not data:
            continue
        rows, units = as_rows(header, data, MAX_ROWS)
        caption = node.find("caption")
        found.append(Table(title=_words(caption) if caption is not None else None, rows=rows, units=units,
                               total=len(data)))
    return Page(url=url, title=_title(tree), tables=found)
