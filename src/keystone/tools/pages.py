"""Reading one web page: fetched through the address guard within size and time limits, then turned into clean text
(trafilatura, extra `[web]`) or into its tables. A PDF is read as an attached one is, in a process of its own. Nothing
here talks to a model; `fetch_page` in `keystone.tools.web` decides which addresses may be read and shows the
result."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
from pydantic import BaseModel, Field

from keystone.core.addresses import on_site
from keystone.core.errors import KeystoneError, require_extra
from keystone.core.http import client, read_within
from keystone.documents.config import PictureConfig, ReadLimits
from keystone.documents.model import DocumentError, Passage, Table
from keystone.documents.passages import passages
from keystone.documents.pictures import look_at_pages
from keystone.documents.showing import placed
from keystone.documents.tabular import as_rows
from keystone.documents.worker import read_file
from keystone.tools.config import FetchConfig

HTML = ("text/html", "application/xhtml+xml")
PDF = ("application/pdf", "application/x-pdf")
UNNAMED = ("application/octet-stream", "binary/octet-stream")
"""What a server says that doesn't know what it sends: read when it is a PDF."""
MAX_TABLES, MAX_ROWS = 20, 500
"""Read from one page: its tables, and the rows of each."""
MAX_REDIRECTS = 5
PDFS_AT_ONCE = 2
"""Each is read by a process of its own."""


class PageError(KeystoneError):
    code = "web.page_failed"


class Page(BaseModel):
    url: str
    title: str | None = None
    published: str | None = None
    passages: list[str | Passage] = Field(default_factory=list, description="those of a PDF know their page")
    tables: list[Table] = Field(default_factory=list)
    pages: int | None = Field(default=None, description="how many a PDF has")
    notes: list[str] = Field(default_factory=list, description="what could not be read")
    pictures: list[int] = Field(default_factory=list, description="a PDF's pages with a picture nobody read")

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

    def __init__(self, config: FetchConfig | None = None, transport: httpx.AsyncBaseTransport | None = None, *,
                 limits: ReadLimits | None = None) -> None:
        self.config = config or FetchConfig()
        self.transport = transport
        self.limits = limits or ReadLimits()
        """What reading one PDF may cost."""
        self._reading: asyncio.Semaphore | None = None

    async def read(self, url: str, *, tables: bool = False) -> Page:
        final, kind, body, encoding = await self._get(url)
        if body.startswith(b"%PDF-") or kind in PDF:
            return await self._pdf(url, final, body, tables)
        if kind in UNNAMED:
            raise PageError(f"{url} is a file of an unknown kind, not a web page or a PDF")
        if kind.startswith("text/plain"):
            return Page(url=final, passages=[*passages(body.decode(encoding or "utf-8", "replace"))])
        page = await asyncio.to_thread(page_tables if tables else page_text, body, final, encoding)
        if not (page.tables if tables else page.passages):
            raise PageError(f"{url} has no {'tables' if tables else 'readable text'}",
                            fix="the page may need a browser to show its content: try another source")
        return page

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
        if on_site(str(request.url), self.config.blocked_sites):
            raise PageError(f"{request.url.host} is a site that may not be read here")

    async def _get(self, url: str) -> tuple[str, str, bytes, str | None]:
        try:
            async with asyncio.timeout(self.config.timeout), client(
                    timeout=self.config.timeout, guard=True, allow_networks=self.config.allow_networks,
                    transport=self.transport, max_redirects=MAX_REDIRECTS,
                    event_hooks={"request": [self._not_blocked]},
                    headers={"User-Agent": "keystone-agents", "Accept": "text/html, application/pdf;q=0.9, "
                                                                      "text/plain;q=0.8"}) as http, \
                    http.stream("GET", url) as response:
                if response.status_code >= 400:
                    raise PageError(f"{url} answered {response.status_code}")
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
            raise PageError(f"{url} took longer than {self.config.timeout:g} seconds") from exc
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


def page_text(body: bytes, url: str, encoding: str | None = None) -> Page:
    """The page's main text without menus, adverts and comments; links keep their targets."""
    trafilatura = require_extra("trafilatura", "web")
    tree = _html(body, encoding)
    for mark in tree.xpath("//sup[.//a[starts-with(@href, '#')]] | //*[contains(@class, 'editsection')]"):
        mark.drop_tree()  # footnote numbers and edit links
    found = trafilatura.bare_extraction(tree, url=url, with_metadata=True, include_comments=False,
                                        include_links=True, include_tables=True)
    if found is None:
        return Page(url=url)
    return Page(url=url, title=found.title, published=found.date, passages=[*passages(found.text or "")])


def _words(node: Any) -> str:
    return " ".join(" ".join(node.itertext()).split())


def page_tables(body: bytes, url: str, encoding: str | None = None) -> Page:
    """The page's data tables as rows, numbers as numbers. Tables used for layout (no two rows of two cells) and
    tables around other tables are left out."""
    tree = _html(body, encoding)
    found: list[Table] = []
    for node in tree.iter("table"):
        if node.find(".//table") is not None or len(found) == MAX_TABLES:
            continue
        lines = [([_words(c) for c in row.iter("td", "th")], row.find("td") is None) for row in node.iter("tr")]
        lines = [(cells, head) for cells, head in lines if any(cells)]
        if len(lines) < 2 or max(len(cells) for cells, _ in lines) < 2:
            continue
        header, data = lines[0][0], [cells for cells, head in lines[1:] if not head]
        if not data:
            continue
        rows, units = as_rows(header, data, MAX_ROWS)
        caption = node.find("caption")
        found.append(Table(title=_words(caption) if caption is not None else None, rows=rows, units=units,
                               total=len(data)))
    title = tree.find(".//title")
    return Page(url=url, title=_words(title) if title is not None else None, tables=found)
