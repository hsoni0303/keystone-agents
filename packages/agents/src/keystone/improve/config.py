"""The `improve:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict
from keystone.evals.config import ModelOrImpl


class ImproveConfig(Strict):
    """How agents learn from their mistakes: `keystone improve`."""

    writer: ModelOrImpl = Field(default_factory=ModelOrImpl, description=(
        "who writes the lessons; take the strongest model you have"))
    tries: int = Field(default=6, ge=1, description=(
        "how many lessons are tried in one go; one that may not be a lesson is written again and doesn't count"))
    runs: int = Field(default=3, ge=1, description="runs of each case, with the lessons and without, that decide")
    try_runs: int = Field(default=2, ge=1, description="runs of each case while trying")
