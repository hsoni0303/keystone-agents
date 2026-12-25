"""The `todos:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict


class TodosConfig(Strict):

    own_words: bool = Field(default=True, description=(
        "what the person asks for in their own words goes on the list at once; false: every item an agent writes is a "
        "suggestion they accept first"))
    per_question: int = Field(default=5, ge=1, description="items an agent may write down for one question")
    most: int = Field(default=200, ge=1, description="items a person may have that are neither done nor dropped")
