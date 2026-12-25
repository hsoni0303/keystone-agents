"""The `notes:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict


class NotesConfig(Strict):

    most: int = Field(default=500, ge=1, description="notes a person may have")
    chars: int = Field(default=20_000, ge=1, description="how long one may be; a longer one is refused, never cut")
    hits: int = Field(default=5, ge=1, description="notes an agent is shown at once, those that fit best")
