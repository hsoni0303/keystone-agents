"""`tools.yaml`: what an HTTP API's OpenAPI contract can't say about exposing it to agents (scopes, risk, partition,
batching, paging, fields that must never leave the server)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field

from keystone.core import yamlio
from keystone.core.errors import ConfigError
from keystone.core.strict import Strict
from keystone.mcp.facts import PARTITION_HEADER, Batch, Role

Level = Literal["read", "simulation", "download", "request", "write", "destructive"]
CALLABLE: frozenset[str] = frozenset({"read", "simulation"})
"""Only these risk levels become tools; every other operation stays out of the catalogue (G12)."""


class Partition(Strict):
    """A tenant, region or store the caller is fixed to: the header's value is sent as `param` on every upstream call
    that has it, and `param` is taken out of the tools' arguments so a model can't pick another partition."""

    param: str
    header: str = PARTITION_HEADER
    values: list[str] = Field(default_factory=list)
    hides: dict[str, list[str]] = Field(default_factory=dict)
    required: bool = False


class Paging(Strict):
    """How a source cuts lists: keystone asks for one row more than it shows, so a cut is always known. Where a source
    has no paging of its own, keystone's server cuts what it sent."""

    limit_param: str = "limit"
    offset_param: str = Field(default="offset", description="the source's parameter for the first row of a page")
    default: int = Field(default=50, ge=1)
    max: int = Field(default=500, ge=1)


class ToolRule(Strict):
    kind: Literal["view", "rows", "master"] | None = None
    description: str | None = None
    batch: Batch | None = None
    whole: bool = False
    as_of: str | None = Field(default=None, description="the field with the time the figures are from")
    origin: str | None = Field(default=None, description="who publishes the figures, as a reader knows them")
    outside: bool = Field(default=False, description="passes on what people outside wrote")
    keys: list[str] = Field(default_factory=list, description="row fields kept when `fields` cuts a row")
    units: dict[str, str] = Field(default_factory=dict)
    meanings: dict[str, str] = Field(default_factory=dict)


class ServiceConfig(Strict):
    service: str
    openapi: str
    base_url: str = ""
    names: dict[str, str] = Field(default_factory=dict, description="'METHOD /path' -> tool name, to settle clashes")
    scopes: dict[str, list[str]] = Field(default_factory=dict, description="scope -> tool-name patterns")
    risk: dict[Level, list[str]] = Field(default_factory=dict, description="level -> 'METHOD /path' patterns")
    unavailable: dict[str, str] = Field(default_factory=dict, description="'METHOD /path' -> why, and what instead")
    partition: Partition | None = None
    paging: Paging = Field(default_factory=Paging)
    param_roles: dict[str, Role] = Field(default_factory=dict)
    forbidden_fields: list[str] = Field(default_factory=list)
    tools: dict[str, ToolRule] = Field(default_factory=dict)
    require_token: bool = Field(default=False, description="refuse calls that carry no Authorization bearer")
    timeout: float = 30.0
    retries: int = Field(default=3, ge=1)
    max_parallel: int = Field(default=8, ge=1)

    root: Path = Field(default=Path(), exclude=True)

    def openapi_source(self) -> str | Path:
        """The contract's URL, or its file next to `tools.yaml`."""
        if self.openapi.startswith(("http://", "https://")):
            return self.openapi
        return (self.root / self.openapi).resolve()


def load_service(path: str | Path) -> ServiceConfig:
    """Read a `tools.yaml` (a file, or a folder holding one)."""
    file = Path(path)
    file = file / "tools.yaml" if file.is_dir() else file
    if not file.exists():
        raise ConfigError(f"no tools.yaml at {file}", fix="give the service folder or its tools.yaml")
    data = yamlio.read(file)
    if not isinstance(data, dict):
        raise ConfigError(f"{file} is not a mapping")
    return ServiceConfig.model_validate({**data, "root": file.parent})
