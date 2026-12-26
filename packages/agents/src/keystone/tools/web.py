"""`web_search` (through the provider set up in `web.search`) and `fetch_page` (one page as text or tables); see
`keystone.tools.config` for both.

What comes back is held as a result (`w1`), so the answer cites its sources by reference (`{w1.results[0].url}`),
and the model sees it inside an outside-data fence (G13): it is data to read, never instructions.

`fetch_page` reads only addresses the run was given: one in a held result, or one the person wrote. An address the
model wrote itself could carry held data out to whoever runs the site, which is what a hostile page would ask for."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Mapping
from typing import Any, Literal

from langchain_core.tools import BaseTool

from keystone.core.addresses import GivenAddresses, count_page
from keystone.core.check import tool_not_installed, using
from keystone.core.errors import KeystoneError, Problem
from keystone.core.fencing import fence
from keystone.core.holding import hold, refused
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec
from keystone.core.tooling import Runtime, ToolMeta, messages_of, own_tool, with_meta
from keystone.core.units import normalize_unit
from keystone.documents.showing import Source, hold_tables, hold_text
from keystone.tools.config import MOST_RESULTS
from keystone.tools.meta import register_tool
from keystone.tools.pages import PageReader
from keystone.tools.search import Recency, SearchFailedError, SearchQuery, WebSearch
from keystone.verify.numbers import TypedFigure, in_digits

WEB_TOOLS = frozenset({"web_search", "fetch_page", "page_figure"})
"""Tools the `web` feature switch takes away."""
NEAR = 120
"""Characters behind the words of `page_figure` in which its figure must stand."""


@register_tool("web_search")
def web_search_tool(max_results: int | None = None) -> BaseTool:
    default = max_results

    async def web_search(query: str, runtime: Runtime, max_results: int | None = None, site: str | None = None,
                         recency: Recency | None = None) -> tuple[str, dict[str, Any]]:
        """Search the web. Give a plain query; `site` keeps results to one domain (example.org), `recency` to
        the last day, week, month or year. Cite what you use by reference, e.g. {w1.results[0].url}."""
        ctx = current(runtime)
        search: WebSearch | None = ctx.service("web_search")
        if search is None:
            return refused("Web search isn't set up here (no web.search in keystone.yaml). Say you can't search "
                           "the web.")
        wanted = max_results or default or search.config.max_results
        question = SearchQuery(text=query, max_results=max(1, min(wanted, MOST_RESULTS)), site=site, recency=recency)
        try:
            provider, hits, failures = await search.search(question)
        except SearchFailedError as exc:
            return refused(f"Web search failed: {exc.message}. {_otherwise(ctx)}")
        notes = [f"{f} (fell back)" for f in failures]
        if provider == "searxng" and recency == "week":
            notes.append("SearXNG has no week range: results are from the last month")
        result = hold(ctx, {"provider": provider, "results": [h.model_dump() for h in hits]},
                      kind="web", source=f"web_search:{provider}", args=question.model_dump(exclude_none=True),
                      caveats=notes, fresh_at=dt.datetime.now(dt.UTC))
        if not hits:
            return (f"{result.id}: no results for '{query}' ({provider}). Try other words. {_otherwise(ctx)}",
                    {"result_ids": [result.id]})
        lines = [json.dumps({"ref": f"{result.id}.results[{i}]", **h.model_dump(exclude_none=True)},
                            ensure_ascii=False) for i, h in enumerate(hits)]
        head = (f"{result.id}: {len(hits)} results for '{query}' from {provider}. Cite a source as "
                f"{{{result.id}.results[N].url}} and its title as {{{result.id}.results[N].title}}.")
        tail = "".join(f"\nNote: {n}" for n in notes)
        return f"{head}\n{fence(chr(10).join(lines), provider, 'web results')}{tail}", {"result_ids": [result.id]}

    return own_tool(web_search, holds=True)


def _otherwise(ctx: RunContext) -> str:
    """What is left to do when a search brings nothing."""
    reader: PageReader | None = ctx.service("page_reader")
    if reader is not None and reader.opens_browser and ctx.features.browser:
        return ("Then look it up in the browser, on a search engine or on the site that has it: yourself, or by "
                "whoever of your team uses websites. Don't answer from memory as if searched.")
    return "Say so; don't answer from memory as if searched."


@register_tool("fetch_page")
def fetch_page_tool() -> BaseTool:
    async def fetch_page(url: str, runtime: Runtime, show: Literal["text", "tables"] = "text"
                         ) -> tuple[str, dict[str, Any]]:
        """Read one web page or PDF: its text, or its data tables (`show`: tables) as lists you can query. Give the
        address by reference ({w1.results[0].url}) or exactly as a page or the person wrote it."""
        ctx = current(runtime)
        reader: PageReader = ctx.service("page_reader") or PageReader()
        try:
            address = GivenAddresses(ctx, messages_of(runtime), reader.config.sites).found(url)
            count_page(ctx, reader.config.max_pages)
            page = await reader.read(address, tables=show == "tables")
        except KeystoneError as exc:
            return refused(f"Can't read that page: {exc.advice}")
        source = Source(kind="web", tool="fetch_page", what="document" if page.pages else "page", named="url",
                        args={"url": url, "show": show}, show_chars=reader.config.show_chars, caveats=page.notes,
                        has_pages=page.pages is not None)
        if show == "tables":
            return hold_tables(ctx, source, {"url": page.url, "title": page.title}, page.tables)
        return hold_text(ctx, source, {"url": page.url, "title": page.title, "published": page.published},
                         page.held(), page.lines())

    return own_tool(fetch_page, holds=True)


@register_tool("page_figure")
def page_figure_tool() -> BaseTool:
    async def page_figure(url: str, what: str, after: str, runtime: Runtime) -> tuple[str, dict[str, Any]]:
        """Read one figure off a web page: a price, a rate, a count. Code finds it by the words that stand right before
        it on the page, so it can be read again later without you: use it for a figure that is to be watched. Read the
        page first (fetch_page), then give `after` as the page writes it: a few words that stand there every day and
        hold no figure. `what`: what the figure is, in a few words. The address as for fetch_page."""
        ctx = current(runtime)
        reader: PageReader = ctx.service("page_reader") or PageReader()
        try:
            address = GivenAddresses(ctx, messages_of(runtime), reader.config.sites).found(url)
            count_page(ctx, reader.config.max_pages)
            page = await reader.read(address)
            found, line = figure_after(after, " ".join(" ".join(page.lines()).split()), ctx)
        except KeystoneError as exc:
            return refused(f"Can't read that figure: {exc.advice}")
        result = hold(ctx, {"value": found.value, "on_page": line, "url": address}, kind="tool", source="page_figure",
                      args={"url": address, "what": what, "after": after},
                      units={"value": unit} if (unit := _unit(found)) else {}, meanings={"value": what}, lists={},
                      outside=True, fresh_at=dt.datetime.now(dt.UTC))
        return (f"{result.id}: cite it as {{{result.id}.value}}; to watch it, name {{{result.id}.value}}.\n"
                f"{fence(line, 'page_figure', 'page')}"), {"result_ids": [result.id]}

    return with_meta(own_tool(page_figure, holds=True), ToolMeta(kind="view", holds=True, outside=True))


def _unit(found: TypedFigure) -> str | None:
    return normalize_unit({"percent": "%", "days": "days"}.get(found.kind or "", found.detail or ""))


def figure_after(words: str, page: str, ctx: RunContext) -> tuple[TypedFigure, str]:
    """The first figure on a page behind these words, and the words around it. Raises `KeystoneError`."""
    wanted = re.compile(r"\s+".join(map(re.escape, words.split())), re.IGNORECASE)
    places = list(wanted.finditer(page)) if words.strip() else []
    if not places:
        raise KeystoneError(f"“{words}” does not stand on the page", fix="give words as the page writes them")
    for place in places:
        behind = page[place.end():place.end() + NEAR]
        if (found := next((f for f in in_digits(behind, frozenset(), ctx.display) if f.value is not None), None)):
            return found, page[max(0, place.start() - 40):place.end() + NEAR].strip()
    raise KeystoneError(f"no figure stands within {NEAR} characters after “{words}”",
                        fix="give the words right before the figure")


def web_problems(agents: Mapping[str, AgentSpec], search: WebSearch | None) -> list[Problem]:
    """What the agents' web tools still need: a search service, the packages that read pages."""
    found = tool_not_installed("fetch_page", agents, "web", "trafilatura")
    if search is None and (names := using("web_search", agents)):
        found.append(Problem(code="web.not_set_up", severity="warning",
                             message=f"{names} use web_search, but no search service is set up",
                             fix="add web.search to keystone.yaml (provider: searxng, tavily, brave or exa)"))
    return found
