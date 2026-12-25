"""Markdown as passages and tables: a file, or a page written out by a model that looked at it."""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Any

from keystone.core.errors import require_extra
from keystone.documents.building import cut, laid_out, make_table
from keystone.documents.config import ReadLimits
from keystone.documents.model import Passage, Table


class _HtmlTables(HTMLParser):
    """The tables of a piece of HTML: a model writes one so when its cells span."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[tuple[Any, str]]]] = []
        self._cell: list[str] | None = None
        self._spans = (1, 1)
        self._covered: dict[tuple[int, int], tuple[Any, str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.tables.append([])
            self._covered = {}
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1]:
            given = {k: int(v) for k, v in attrs if v and v.isdigit()}
            self._cell, self._spans = [], (given.get("rowspan", 1), given.get("colspan", 1))

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            table = self.tables[-1]
            row, line = len(table) - 1, table[-1]
            self._reach(row, line)
            place = ((row, len(line)), " ".join("".join(self._cell).split()))
            down, across = (min(n, 100) for n in self._spans)
            for _ in range(across):
                for dr in range(1, down):
                    self._covered[row + dr, len(line)] = place
                line.append(place)
            self._cell = None
        elif tag == "tr" and self.tables and self.tables[-1]:
            self._reach(len(self.tables[-1]) - 1, self.tables[-1][-1])

    def _reach(self, row: int, line: list[tuple[Any, str]]) -> None:
        """Fill the places a cell above spans into."""
        while (row, len(line)) in self._covered:
            line.append(self._covered.pop((row, len(line))))


def _plain(inline: Any) -> str:
    """What a reader sees of a line, without its marks."""
    parts = [" " if c.type in ("softbreak", "hardbreak") else c.content for c in inline.children or []
             if c.type in ("text", "code_inline", "softbreak", "hardbreak")]
    return "".join(parts).strip()


def _grid(tokens: list[Any], at: int) -> tuple[list[list[str]], int]:
    """The table that opens at `tokens[at]`, and where it closes."""
    lines: list[list[str]] = []
    while tokens[at].type != "table_close":
        if tokens[at].type == "tr_open":
            lines.append([])
        elif tokens[at].type == "inline":
            lines[-1].append(_plain(tokens[at]))
        at += 1
    return lines, at


def read_markdown(text: str, page: int | None, limits: ReadLimits) -> tuple[list[Passage], list[Table]]:
    """Its text under its headings, and its tables."""
    tokens = require_extra("markdown_it", "files").MarkdownIt("commonmark").enable("table").parse(_unwrapped(text))
    passages: list[Passage] = []
    tables: list[Table] = []
    heading, block, at = "", list[str](), 0

    def keep(lines: list[list[str]]) -> None:
        table = make_table(lines, limits, title=heading or None, page=page)
        if table is not None:
            tables.append(table)
        else:
            block.extend(" ".join(filter(None, line)) for line in lines)

    while at < len(tokens):
        token = tokens[at]
        if token.type == "heading_open":
            passages += cut("\n".join(block), page, heading)
            at += 1
            heading, block = _plain(tokens[at]), []
        elif token.type == "table_open":
            lines, at = _grid(tokens, at)
            keep(lines)
        elif token.type == "html_block" and "<table" in token.content.lower():
            parser = _HtmlTables()
            parser.feed(token.content)
            for cells in parser.tables:
                keep(laid_out([row for row in cells if row]))
        elif token.type in ("fence", "code_block", "html_block"):
            block.append(token.content.strip())
        elif token.type == "inline":
            block.append(_plain(token))
        at += 1
    return passages + cut("\n".join(block), page, heading), tables


def _unwrapped(text: str) -> str:
    """The Markdown of a reply that put all of it in one fence."""
    lines = text.strip().splitlines()
    fenced = len(lines) > 1 and lines[0].lower() in ("```", "```markdown", "```md", "```html") and lines[-1] == "```"
    return "\n".join(lines[1:-1]) if fenced else text
