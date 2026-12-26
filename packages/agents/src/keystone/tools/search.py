"""Web search providers behind one interface: SearXNG (self-hosted, no key), Tavily, Brave and Exa (your own key and
their terms), and `langchain` for any LangChain search tool. A plug-in adds its own with
`SEARCH_PROVIDERS.register("name", factory)`; the factory takes the provider's config and an HTTP transport.

Every provider answers the same question (`SearchQuery`) with the same hits (`SearchHit`), so the tool, the checks
and the person see one shape whichever service found them. `WebSearch` tries the configured providers in order."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Sequence
from html import unescape
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel

from keystone.core.addresses import on_site
from keystone.core.errors import KeystoneError
from keystone.core.http import bearer, client, request_with_retry
from keystone.core.plugins import Registry, import_object, registry
from keystone.tools.config import SearchProviderConfig, WebSearchConfig

Recency = Literal["day", "week", "month", "year"]
SNIPPET_CHARS = 600
"""Of a result's text: some providers send whole pages."""
DAYS = {"day": 1, "week": 7, "month": 31, "year": 365}


class SearchQuery(BaseModel):
    text: str
    max_results: int = 5
    site: str | None = None
    recency: Recency | None = None


class SearchHit(BaseModel):
    title: str
    url: str
    snippet: str = ""
    published: str | None = None


class SearchFailedError(KeystoneError):
    code = "web.search_failed"


class SearchProvider(Protocol):
    name: str

    async def search(self, query: SearchQuery) -> list[SearchHit]: ...


ProviderFactory = Callable[[SearchProviderConfig, httpx.AsyncBaseTransport | None], SearchProvider]
SEARCH_PROVIDERS: Registry[ProviderFactory] = registry("web_search_providers")


def _hit(title: Any, url: Any, snippet: Any = "", published: Any = None) -> SearchHit | None:
    if not url:
        return None
    text = " ".join(unescape(str(snippet or "")).split())
    return SearchHit(title=unescape(str(title or url)), url=str(url), snippet=text[:SNIPPET_CHARS],
                     published=str(published) if published else None)


def _hits(found: list[SearchHit | None], limit: int) -> list[SearchHit]:
    return [h for h in found if h is not None][:limit]


def _with_site(query: SearchQuery) -> str:
    return f"{query.text} site:{query.site}" if query.site else query.text


class HttpProvider:
    """A provider reached over HTTP with keystone's client: timeouts, retries on transient failures."""

    name = "http"
    default_url = ""

    def __init__(self, config: SearchProviderConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self.transport = transport
        self.url = (config.url or self.default_url).rstrip("/")

    @property
    def key(self) -> str:
        return self.config.api_key.get_secret_value() if self.config.api_key else ""

    async def _send(self, method: str, url: str, **kwargs: Any) -> Any:
        async with client(timeout=self.config.timeout, transport=self.transport) as http:
            response = await request_with_retry(http, method, url, **kwargs)
        if response.status_code in (401, 403):
            raise SearchFailedError(f"{self.name} refused the request ({response.status_code})",
                                    fix=self.refused_fix)
        if response.status_code >= 400:
            raise SearchFailedError(f"{self.name} answered {response.status_code}: {response.text[:200]}")
        return response.json()

    refused_fix = "check the provider's api_key"


class SearXNG(HttpProvider):
    """Your own SearXNG (AGPL, run as a service; keystone only calls it over HTTP)."""

    name = "searxng"
    refused_fix = "add json to search.formats in SearXNG's settings.yml"
    RANGES = {"day": "day", "week": "month", "month": "month", "year": "year"}  # SearXNG has no week

    async def search(self, query: SearchQuery) -> list[SearchHit]:
        params: dict[str, Any] = {"q": _with_site(query), "format": "json", **self.config.options}
        if query.recency:
            params["time_range"] = self.RANGES[query.recency]
        data = await self._send("GET", f"{self.url}/search", params=params)
        found = data.get("results") or []
        if not found and (silent := data.get("unresponsive_engines")):
            raise SearchFailedError(
                "SearXNG could not search: " + ", ".join(f"{name} ({why})" for name, why in silent),
                fix="try again in some minutes, switch on more engines in its settings.yml, or name a second provider")
        return _hits([_hit(r.get("title"), r.get("url"), r.get("content"), r.get("publishedDate")) for r in found],
                     query.max_results)


class Tavily(HttpProvider):
    name = "tavily"
    default_url = "https://api.tavily.com"

    async def search(self, query: SearchQuery) -> list[SearchHit]:
        body: dict[str, Any] = {"query": query.text, "max_results": query.max_results, **self.config.options}
        if query.site:
            body["include_domains"] = [query.site]
        if query.recency:
            body["time_range"] = query.recency
        data = await self._send("POST", f"{self.url}/search", json=body,
                                headers=bearer(self.key))
        return _hits([_hit(r.get("title"), r.get("url"), r.get("content"), r.get("published_date"))
                      for r in data.get("results") or []], query.max_results)


class Brave(HttpProvider):
    name = "brave"
    default_url = "https://api.search.brave.com"
    FRESHNESS = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}
    MOST_RESULTS = 20
    """It refuses a request for more."""

    async def search(self, query: SearchQuery) -> list[SearchHit]:
        params: dict[str, Any] = {"q": _with_site(query), "count": min(query.max_results, self.MOST_RESULTS),
                                  **self.config.options}
        if query.recency:
            params["freshness"] = self.FRESHNESS[query.recency]
        data = await self._send("GET", f"{self.url}/res/v1/web/search", params=params,
                                headers={"X-Subscription-Token": self.key, "Accept": "application/json"})
        results = (data.get("web") or {}).get("results") or []
        return _hits([_hit(r.get("title"), r.get("url"), r.get("description"), r.get("page_age") or r.get("age"))
                      for r in results], query.max_results)


class Exa(HttpProvider):
    name = "exa"
    default_url = "https://api.exa.ai"

    async def search(self, query: SearchQuery) -> list[SearchHit]:
        body: dict[str, Any] = {"query": query.text, "numResults": query.max_results,
                                "contents": {"highlights": True}, **self.config.options}
        if query.site:
            body["includeDomains"] = [query.site]
        if query.recency:
            since = dt.datetime.now(dt.UTC) - dt.timedelta(days=DAYS[query.recency])
            body["startPublishedDate"] = since.isoformat(timespec="seconds").replace("+00:00", "Z")
        data = await self._send("POST", f"{self.url}/search", json=body, headers={"x-api-key": self.key})
        return _hits([_hit(r.get("title"), r.get("url"), " … ".join(r.get("highlights") or []) or r.get("text"),
                           r.get("publishedDate")) for r in data.get("results") or []], query.max_results)


class LangChainSearch:
    """Any LangChain search tool (`tool: pkg.mod:obj`, an instance or a class made with `options`)."""

    name = "langchain"

    def __init__(self, config: SearchProviderConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        target = import_object(str(config.tool))
        self.tool = target(**config.options) if isinstance(target, type) else target

    async def search(self, query: SearchQuery) -> list[SearchHit]:
        found = await self.tool.ainvoke({"query": _with_site(query)})
        if isinstance(found, str):
            try:
                found = json.loads(found)
            except ValueError:
                return [SearchHit(title=query.text, url="", snippet=found[:SNIPPET_CHARS])]
        items = found.get("results", []) if isinstance(found, dict) else found
        return _hits([_hit(r.get("title"), r.get("url") or r.get("link") or r.get("href"),
                           r.get("content") or r.get("snippet") or r.get("body"), r.get("date"))
                      for r in items if isinstance(r, dict)], query.max_results)


for _provider in (SearXNG, Tavily, Brave, Exa, LangChainSearch):
    SEARCH_PROVIDERS.register(_provider.name, _provider)


class WebSearch:
    """The configured providers, tried in order until one answers."""

    def __init__(self, config: WebSearchConfig, transport: httpx.AsyncBaseTransport | None = None, *,
                 blocked: Sequence[str] = ()) -> None:
        """`blocked`: sites that are left out of what is found."""
        self.config, self.blocked = config, list(blocked)
        self.providers: list[SearchProvider] = [SEARCH_PROVIDERS.get(p.provider)(p, transport)
                                                for p in config.providers()]

    async def search(self, query: SearchQuery) -> tuple[str, list[SearchHit], list[str]]:
        """The provider that answered, its hits, and why the ones before it failed."""
        failures: list[str] = []
        for provider in self.providers:
            try:
                hits = await provider.search(query)
                return provider.name, [h for h in hits if not on_site(h.url, self.blocked)], failures
            except (KeystoneError, httpx.HTTPError, ValueError) as exc:
                failures.append(exc.in_a_list if isinstance(exc, KeystoneError) else f"{type(exc).__name__}: {exc}")
        raise SearchFailedError("every web search provider failed: " + "; ".join(failures))
