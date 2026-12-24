"""`evals:` in keystone.yaml: how the project's evals are run and judged. The cases are files of their own."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import Field, model_validator

from keystone.core.plugins import ImplSpec, build_impl
from keystone.core.strict import Strict
from keystone.models import ModelProvider

PARALLEL, TIMEOUT_S, AGAIN = 3, 600, 2
"""How evals run where nobody says otherwise."""


class ModelOrImpl(Strict):
    """One of the project's models, or your own."""

    model: str | None = Field(default=None, description="one of `models:` (default: the default model)")
    impl: ImplSpec | None = Field(default=None, description="your own: `{impl: pkg.mod:Name, config: {}}`")

    @model_validator(mode="before")
    @classmethod
    def _short(cls, value: Any) -> Any:
        return {"impl": value} if isinstance(value, dict) and isinstance(value.get("impl"), str) else value

    def made(self, ours: Callable[[ModelProvider, str | None], Any], models: ModelProvider) -> Any:
        """Yours where one is named, else `ours` with the model."""
        return ours(models, self.model) if self.impl is None else build_impl(self.impl)


class EvalsConfig(Strict):
    """Evals: `keystone eval` runs cases against the project's agents."""

    judge: ModelOrImpl = Field(default_factory=ModelOrImpl, description="who grades what code can't")
    user: ModelOrImpl = Field(default_factory=ModelOrImpl, description="who plays the person in cases with `user:`")
    results: str = Field(default="evals/results", description="the folder that results are kept in")
    labels: str | None = Field(default=None, description=(
        "a file of answers that people graded, which the judge is compared with"))
    parallel: int = Field(default=PARALLEL, ge=1, description="runs at once")
    timeout: float = Field(default=TIMEOUT_S, gt=0, description="seconds one question may take; longer is a failed run")
    again: int = Field(default=AGAIN, ge=0, description=(
        "how often a run is tried again that says nothing about the agent: the model server didn't answer, or the data "
        "changed meanwhile"))
