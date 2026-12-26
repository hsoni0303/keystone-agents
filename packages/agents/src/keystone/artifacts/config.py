"""`artifacts:` in keystone.yaml: files agents make (charts, diagrams, reports, workbooks, slides, exports), how they
look, and kinds of your own.

```yaml
artifacts:
  brand: {name: City Library, mark: ./brand/mark.png}
  theme: {accent: "#1757ac", page: letter}
  kinds:
    slides: {enabled: false}
    reading_list:                                    # a kind of your own
      import: my_library.lists:ReadingList
```
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field

from keystone.core.plugins import ImplSpec
from keystone.core.specparts import CheckMode
from keystone.core.strict import Strict

PALETTE = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
"""Colours of the series, in an order whose neighbours stay apart for colour-blind readers (checked, not guessed)."""


class _Config(Strict):
    model_config = ConfigDict(populate_by_name=True)


class Theme(_Config):
    accent: str = Field(default="#1757ac", pattern=r"^#[0-9a-fA-F]{6}$", description="colour of headings and rules")
    palette: list[str] = Field(default_factory=lambda: list(PALETTE), min_length=1, max_length=8, description=(
        "colours of a chart's series, in order; neighbours must be told apart by colour-blind readers too"))
    gain: str = Field(default="#00805a", pattern=r"^#[0-9a-fA-F]{6}$", description=(
        "colour of a chart's bars above zero, for columns that the pack's labels.yaml calls `signed`"))
    loss: str = Field(default="#cf3f4f", pattern=r"^#[0-9a-fA-F]{6}$", description="and of those below zero")
    font: str | None = Field(default=None, description=(
        "a TrueType file for all text (default: one found on this machine that covers most scripts of Europe)"))
    bold_font: str | None = Field(default=None, description="its bold cut")
    page: Literal["a4", "letter"] = Field(default="a4", description="paper of reports")


class Brand(_Config):
    name: str | None = Field(default=None, description="shown at the top of reports and on the first slide")
    mark: str | None = Field(default=None, description="a PNG or JPEG shown beside the name")
    footer: str | None = Field(default=None, description="a line at the foot of each page")


class KindConfig(_Config):
    import_: str | None = Field(default=None, alias="import", description="a kind of your own, as pkg.mod:Class")
    enabled: bool = Field(default=True, description="whether agents may make it")
    description: str | None = Field(default=None, description="what agents read about it, in place of its own words")
    config: dict[str, Any] = Field(default_factory=dict, description="arguments for the kind, one of ours or your own")


class ArtifactsConfig(_Config):
    dir: str = Field(default="var/artifacts", description="folder for the files, relative to the project")
    keep_days: float | None = Field(default=30, gt=0, description="then they are removed; null: kept")
    model: str | None = Field(default=None, description="the model that writes them (default: the agent's own)")
    effort: Literal["low", "medium", "high"] | None = Field(default=None, description=(
        "how hard that model thinks; `low` is faster (default: as its own settings say)"))
    attempts: int = Field(default=3, ge=0, description="how often a draft is sent back before it is given up")
    checks: dict[str, CheckMode] = Field(default_factory=dict, description=(
        "checks each draft goes through besides ours, by name, such as one of your own: `send_back`, `log` or `off`"))
    guide: str | None = Field(default=None, description=(
        "what everyone who writes a file is told, whatever its kind: your house style"))
    max_rows: int = Field(default=100_000, ge=1, description="rows of one exported list")
    theme: Theme = Field(default_factory=Theme, description="colours, fonts and paper")
    brand: Brand = Field(default_factory=Brand, description="whose files they are")
    browser: Literal["docker"] | ImplSpec | None = Field(default=None, description=(
        "where a small web app is opened and tried before it is handed over: `docker`, the image that `keystone "
        "computer build` makes, in a container of its own without a network; or `{impl: pkg.mod:Browser}` "
        "(default: nowhere)"))
    kinds: dict[str, KindConfig] = Field(default_factory=dict, description=(
        "built-in kinds switched, and your own. `app`, small web apps, is off until it is named here"))
