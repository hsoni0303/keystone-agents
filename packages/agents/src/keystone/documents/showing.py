"""Showing what was read from a page or a file: text as passages to cite, each table held on its own. Used by
`fetch_page`, `read_attachment`, `search_docs` and `read_document`."""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence
from keystone.core.holding import hold, view_of
from keystone.core.results import ListInfo
from keystone.core.run import RunContext
from keystone.documents.model import Table

Shown = tuple[str, dict[str, Any]]
PICTURE = " [a picture on this page was not read]"


@dataclass
class Source:
    """Where the text came from. `named` is the field that names it in a citation: a page's `url`, a file's `file`.
    With `has_pages`, a passage cited reads as that name and the passage's page."""

    kind: str
    tool: str
    what: str
    named: str
    args: dict[str, Any]
    show_chars: int
    caveats: list[str] = field(default_factory=list)
    has_pages: bool = False
    by_code: bool = False
    """Made by code or text a model wrote: its figures can be cited, its words are no source."""
    read_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))


def pages_asked(asked: str) -> range:
    """'3' or '3-5' as pages."""
    match = re.fullmatch(r"\s*(\d+)\s*(?:[-:]\s*(\d+))?\s*", asked)
    if match is None:
        raise KeystoneError(f"'{asked}' is not a page or a range of pages", fix="write pages as '3' or '3-5'")
    first = int(match.group(1))
    return range(first, int(match.group(2) or first) + 1)


def placed(text: str, page: int | None, heading: str | None, *, document: str = "", note: str = "",
           pictures: Collection[int] = ()) -> str:
    """A passage behind the place it is from: "(prices.pdf, page 3, Groups) ...". On one of the pages with `pictures`
    it is said that there is one nobody read: what is looked for may stand there."""
    note += PICTURE if page in pictures else ""
    place = ", ".join(x for x in (document, f"page {page}" if page else "", heading) if x)
    return f"({place}){note} {text}" if place else text


def hold_text(ctx: RunContext, source: Source, about: dict[str, Any], passages: Sequence[Any], lines: Sequence[str]
              ) -> Shown:
    """Hold `passages` with what is known `about` their source; `lines` is how each reads to the model."""
    known = {k: v for k, v in about.items() if v}
    result = hold(ctx, {**known, "passages": list(passages)}, kind=source.kind, source=source.tool, args=source.args,
                  lists={}, caveats=source.caveats, fresh_at=source.read_at, by_code=source.by_code)
    shown: list[str] = []
    used = 0
    for i, line in enumerate(lines):
        if shown and used + len(line) > source.show_chars:
            break
        shown.append(f"[passages[{i}]] {line}")
        used += len(line)
    left = len(lines) - len(shown)
    more = (f" {left} more passages are held, not shown: read_back('{result.id}', part='passages[{len(shown)}]') or "
            "search='...'." if left else "")
    cite = (f"Cite the passage in each sentence that uses it, e.g. ({{{result.id}.passages[0].text}}): it reads as the "
            f"{source.what}'s name and page." if source.has_pages else
            f"Cite the {source.what} as {{{result.id}.{source.named}}} in each sentence that uses it.")
    head = f"{result.id}: the {source.what}'s text in {len(lines)} passages. {cite}{more}"
    body = [*(f"{k}: {v or '(none)'}" for k, v in about.items() if v or k == "title"), *shown]
    return f"{head}\n{fence(chr(10).join(body), source.tool, source.what)}", {"result_ids": [result.id]}


def hold_tables(ctx: RunContext, source: Source, about: dict[str, Any], tables: Sequence[Table]) -> Shown:
    """Hold each table as a list of its own, shown as far as there is room."""
    views: list[str] = []
    ids: list[str] = []
    for table in tables:
        value = {**about, "title": table.title or about.get("title"), "page": table.page, "rows": table.rows}
        result = hold(ctx, {k: v for k, v in value.items() if v is not None}, kind=source.kind, source=source.tool,
                      args=source.args, units=table.units, caveats=source.caveats,
                      lists={"rows": ListInfo(returned=len(table.rows), total=table.total,
                                              truncated=table.total > len(table.rows))},
                      fresh_at=source.read_at, by_code=source.by_code)
        ids.append(result.id)
        view = view_of(ctx, result)[0]
        fits = not views or sum(map(len, views)) + len(view) <= source.show_chars
        views.append(view if fits else
                     f"{result.id}: {len(table.rows)} rows, held, not shown: read_back('{result.id}')")
    head = (f"{len(ids)} tables, each held on its own ({', '.join(ids)}). Work with one through query or calculate, "
            f"e.g. source {{{ids[0]}.rows}}; cite the {source.what} as {{{ids[0]}.{source.named}}}.")
    return "\n".join([head, *views]), {"result_ids": ids}
