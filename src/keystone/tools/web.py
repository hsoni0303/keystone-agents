"""`web_search` (through the provider set up in `web.search`) and `fetch_page` (one page as text or tables); see
`keystone.tools.config` for both.

What comes back is held as a result (`w1`), so the answer cites its sources by reference (`{w1.results[0].url}`),
and the model sees it inside an outside-data fence (G13): it is data to read, never instructions.

`fetch_page` reads only addresses the run was given: one in a held result, or one the person wrote. An address the
model wrote itself could carry held data out to whoever runs the site, which is what a hostile page would ask for."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping
from typing import Any, Literal

from langchain_core.tools import BaseTool

from keystone.core.addresses import GivenAddresses, count_page
from keystone.core.check import tool_not_installed, using
from keystone.core.errors import KeystoneError, Problem
from keystone.core.fencing import fence
from keystone.core.holding import hold, refused
from keystone.core.run import current
from keystone.core.specs import AgentSpec
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.documents.showing import Source, hold_tables, hold_text
from keystone.tools.config import MOST_RESULTS
from keystone.tools.meta import register_tool
from keystone.tools.pages import PageReader
from keystone.tools.search import Recency, SearchFailedError, SearchQuery, WebSearch

WEB_TOOLS = frozenset({"web_search", "fetch_page"})
"""Tools the `web` feature switch takes away."""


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
            return refused(f"Web search failed: {exc.message}. Say so; don't answer from memory as if searched.")
        notes = [f"{f} (fell back)" for f in failures]
        if provider == "searxng" and recency == "week":
            notes.append("SearXNG has no week range: results are from the last month")
        result = hold(ctx, {"provider": provider, "results": [h.model_dump() for h in hits]},
                      kind="web", source=f"web_search:{provider}", args=question.model_dump(exclude_none=True),
                      caveats=notes, fresh_at=dt.datetime.now(dt.UTC))
        if not hits:
            return f"{result.id}: no results for '{query}' ({provider}).", {"result_ids": [result.id]}
        lines = [json.dumps({"ref": f"{result.id}.results[{i}]", **h.model_dump(exclude_none=True)},
                            ensure_ascii=False) for i, h in enumerate(hits)]
        head = (f"{result.id}: {len(hits)} results for '{query}' from {provider}. Cite a source as "
                f"{{{result.id}.results[N].url}} and its title as {{{result.id}.results[N].title}}.")
        tail = "".join(f"\nNote: {n}" for n in notes)
        return f"{head}\n{fence(chr(10).join(lines), provider, 'web results')}{tail}", {"result_ids": [result.id]}

    return own_tool(web_search, holds=True)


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


def web_problems(agents: Mapping[str, AgentSpec], search: WebSearch | None) -> list[Problem]:
    """What the agents' web tools still need: a search service, the packages that read pages."""
    found = tool_not_installed("fetch_page", agents, "web", "trafilatura")
    if search is None and (names := using("web_search", agents)):
        found.append(Problem(code="web.not_set_up", severity="warning",
                             message=f"{names} use web_search, but no search service is set up",
                             fix="add web.search to keystone.yaml (provider: searxng, tavily, brave or exa)"))
    return found
