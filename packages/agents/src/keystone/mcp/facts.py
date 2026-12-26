"""What an MCP server says about each of its tools, in the tool's `_meta` under `keystone`: the client reads these so
nothing about a tool is hard-coded in the agent layer. The server toolkit writes them; any MCP server may."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from keystone.core.strict import Strict

META_KEY = "keystone"
SCOPES_HEADER = "x-keystone-scopes"
PARTITION_HEADER = "x-keystone-partition"

Role = Literal["subject", "population"]


class Batch(Strict):
    """One argument that may take a list: the server reads once per value and answers with one table."""

    model_config = ConfigDict(frozen=True)

    argument: str
    max: int = Field(default=50, ge=1)


class Paging(Strict):
    """How a tool gives a long list in pages: the argument for a page's size, the most it takes, and the argument for
    where a page starts (None: there is no next page)."""

    model_config = ConfigDict(frozen=True)

    limit: str = "limit"
    offset: str | None = None
    max: int = Field(default=500, ge=1)


class ToolFacts(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    scope: str | None = None
    risk: Literal["read", "simulation", "write"] = "read"
    """`write`: it changes something, so each call waits for the person's yes."""
    kind: Literal["view", "rows", "master"] = "view"
    batch: Batch | None = None
    paging: Paging | None = None
    roles: dict[str, Role] = Field(default_factory=dict)
    whole: bool = False
    as_of: str | None = None
    """The field with the time the figures are from."""
    origin: str | None = None
    """Who publishes the figures, as a reader knows them."""
    outside: bool = False
    """It passes on what others wrote, though its server is trusted."""
    units: dict[str, str] = Field(default_factory=dict)
    meanings: dict[str, str] = Field(default_factory=dict)

    def as_meta(self) -> dict[str, Any]:
        return {META_KEY: self.model_dump(exclude_defaults=True)}


def has_facts(meta: dict[str, Any] | None) -> bool:
    """Whether the server described this tool for keystone."""
    return isinstance((meta or {}).get(META_KEY), dict)


def facts_from(meta: dict[str, Any] | None) -> ToolFacts:
    """The facts in an MCP tool's `_meta` (defaults when the server sent none)."""
    found = (meta or {}).get(META_KEY)
    return ToolFacts.model_validate(found) if isinstance(found, dict) else ToolFacts()
