"""`web:` in keystone.yaml: which search service `web_search` uses, and what `fetch_page` may read. Pick one search
provider and give what it needs; list others under `fallback` to try in order when it fails.

```yaml
web:
  search:
    provider: tavily              # searxng | tavily | brave | exa | langchain, or one a plug-in registered
    api_key: env:TAVILY_API_KEY   # keyed providers (tavily, brave, exa)
    fallback:
      - provider: searxng
        url: http://localhost:8888  # your own SearXNG, with `json` in its search.formats
  fetch:
    sites: [example.org]            # sites whose addresses the model may write itself (see FetchConfig)
```
"""

from __future__ import annotations

from typing import Any

from pydantic import Field, SecretStr, model_validator

from keystone.core.strict import Strict

NEEDS_KEY = frozenset({"tavily", "brave", "exa"})
NEEDS_URL = frozenset({"searxng"})
MOST_RESULTS = 20
"""What search services give for one question."""


class SearchProviderConfig(Strict):
    provider: str = Field(description="searxng, tavily, brave, exa, langchain, or a plug-in's provider")
    api_key: SecretStr | None = Field(default=None, description="the provider's key (use env:NAME, never the key)")
    url: str | None = Field(default=None, description="the service's address (SearXNG), or another endpoint")
    tool: str | None = Field(default=None, description="langchain: the search tool to call, as pkg.mod:obj")
    options: dict[str, Any] = Field(default_factory=dict, description="extra request fields the provider takes")
    timeout: float = Field(default=20.0, gt=0, description="seconds")

    @model_validator(mode="after")
    def _needs(self) -> SearchProviderConfig:
        if self.provider in NEEDS_KEY and self.api_key is None:
            raise ValueError(f"{self.provider} needs api_key (e.g. api_key: env:{self.provider.upper()}_API_KEY)")
        if self.provider in NEEDS_URL and not self.url:
            raise ValueError(f"{self.provider} needs url: the address of your {self.provider} service")
        if self.provider == "langchain" and not self.tool:
            raise ValueError("langchain needs tool: the search tool to call, as pkg.mod:obj")
        return self


class WebSearchConfig(SearchProviderConfig):
    max_results: int = Field(default=5, ge=1, le=MOST_RESULTS, description=(
        "results when the model doesn't ask for a number"))
    fallback: list[SearchProviderConfig] = Field(default_factory=list, description="tried in order on failure")

    def providers(self) -> list[SearchProviderConfig]:
        first = SearchProviderConfig.model_validate(self.model_dump(include=set(SearchProviderConfig.model_fields)))
        return [first, *self.fallback]


class FetchConfig(Strict):
    """`fetch_page` reads addresses it was given: a held result's, or one the person wrote. The model can't make one
    up, so a hostile page can't have it send data out inside an address. Answers to the person follow the same rule.
    `sites` lifts it for sites you trust: only ones where nobody else can read the visitor log or add a redirect."""

    sites: list[str] = Field(default_factory=list, description="domains (and their subdomains) whose addresses the "
                                                                "model may write itself, in answers too")
    blocked_sites: list[str] = Field(default_factory=list, description=(
        "domains (and their subdomains) closed to agents: not read, not even through a redirect, left out of what a "
        "search finds, and not opened by their browser. A person who has the computer in hand may open them"))
    robots: bool = Field(default=False, description="reads only what a site's robots.txt lets this reader open")
    user_agent: str = Field(default="keystone-agents", min_length=1, description=(
        "the name the reader gives itself, and is meant by in a robots.txt: my-library/1.0 (+https://…)"))
    agreed_sites: list[str] = Field(default_factory=list, description="domains (and their subdomains) that agreed to "
                                                                       "be read, whatever their robots.txt says")
    max_pages: int = Field(default=20, ge=1, description="pages one question may read, over all its agents")
    in_browser: bool = Field(default=True, description=(
        "a page that refuses a plain reader, doesn't answer it or shows it next to nothing is opened in the browser of "
        "the person's computer, where the project has computers"))
    allow_networks: list[str] = Field(default_factory=list, description="private networks that may be read, as CIDR "
                                                                         "(an intranet); all others are refused")
    max_bytes: int = Field(default=3_000_000, gt=0, description="size of one page")
    max_pdf_bytes: int = Field(default=30_000_000, gt=0, description="size of one PDF, read in a process of its own")
    timeout: float = Field(default=20.0, gt=0, description="seconds for the whole page, redirects included")
    pause: float = Field(default=1.0, ge=0, description="seconds between two pages of one site: several at once look "
                                                        "like an attack, and get everybody here shut out")
    show_chars: int = Field(default=12_000, gt=0, description="text shown at once; the rest stays held")


class WebConfig(Strict):
    search: WebSearchConfig | None = Field(default=None, description="the search service of `web_search`")
    fetch: FetchConfig = Field(default_factory=FetchConfig, description="what `fetch_page` may read")
