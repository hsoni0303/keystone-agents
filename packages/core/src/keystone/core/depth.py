"""How deep a question is worked on: steps that a project names under `depth:`, each with what it changes in the agents
that work on it. A question without one is worked on at `normal`, where the project has a step of that name."""

from __future__ import annotations

from typing import Final

from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.principal import Effort
from keystone.core.run import RunContext
from keystone.core.specparts import Limits
from keystone.core.specs import AgentSpec
from keystone.core.strict import Strict

NORMAL: Final = "normal"
RESEARCH: Final = "research"
"""The step for deep research. It is there wherever an agent has `research:`, in keystone's words unless the project has
its own."""
DEPTH: Final = "depth"
"""The service that names the step the running question is worked on at; None: the agents as they are."""


class DepthError(KeystoneError):
    code = "depth.unknown"


class DepthStep(Strict):
    """What is different for the agent that is asked and for its whole team."""

    effort: Effort | None = Field(default=None, description="how hard their models think (default: as each agent says)")
    limits: Limits = Field(default_factory=Limits, description=(
        "what one run of each may use; only what stands here changes"))
    words: str = Field(default="", description=(
        "told to them with the question: what to read besides, and what to look for. This changes an answer more than "
        "longer thinking does"))

    def on(self, spec: AgentSpec) -> AgentSpec:
        """The agent as it works at this step."""
        given = {name: getattr(self.limits, name) for name in self.limits.model_fields_set}
        return spec.model_copy(update={"limits": spec.limits.model_copy(update=given),
                                       "effort": self.effort or spec.effort})


DepthSection = dict[str, DepthStep]
BY_RESEARCH = DepthStep(words=(
    "The person asks for deep research. Whoever has the tool `research` calls it first, before any other look-up, with "
    "all there is to find out, and writes the answer from its evidence: what sources say, where they disagree, and "
    "what was not found, with a link to each source."))


def depth_named(steps: DepthSection, name: str | None) -> str | None:
    """The step a question is worked on at, by what it was asked with."""
    if name is None:
        return NORMAL if NORMAL in steps else None
    if name not in steps:
        raise DepthError(f"there is no depth '{name}'", fix=f"use one of: {', '.join(steps) or 'none are set up'}")
    return name


def depth_words(steps: DepthSection, ctx: RunContext) -> str | None:
    """What stands after the question at this step."""
    step = steps.get(str(ctx.service(DEPTH)))
    return step.words.strip() or None if step is not None else None
