"""The base of what people and models write as fields."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    """Refuses a field it doesn't know: a misspelled setting is an error, not one that is quietly left out."""

    model_config = ConfigDict(extra="forbid")
