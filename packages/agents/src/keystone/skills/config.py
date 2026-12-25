"""The `skills:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict


class SkillsConfig(Strict):

    most: int = Field(default=50, ge=1, description="skills a person may have")
    chars: int = Field(default=6_000, ge=1, description="how long one may be; a longer one is refused, never cut")
    shown: int = Field(default=20, ge=1, description=(
        "skills an agent is told of with a question, those that fit it best; it can still open the others by name"))
    model: str | None = Field(default=None, description="who writes one down from a chat (default: the default model)")
