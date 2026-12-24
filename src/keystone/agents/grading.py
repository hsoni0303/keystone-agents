"""Who else reads what an agent hands in, once the checks have nothing against it, and what the agent is told of it."""

from __future__ import annotations

from pathlib import Path

from keystone.agents.rubric import Grader, told_to
from keystone.agents.sources import TOLD, SourceCheck
from keystone.core.features import Features
from keystone.core.specs import AgentSpec
from keystone.models import ModelProvider
from keystone.verify import Grader as Reader


def graders_of(spec: AgentSpec, on: Features, models: ModelProvider, root: Path) -> list[Reader]:
    ends, found = spec.ending, list[Reader]()
    if ends and ends.rubric and on.rubric:
        found.append(Grader(models, ends.rubric, root))
    if ends and ends.sources and on.sources:
        found.append(SourceCheck(models, ends.sources))
    return found


def looked_for(spec: AgentSpec, on: Features, root: Path) -> list[str]:
    """What the agent is told that others look for in what it hands in."""
    sources = on.sources and spec.ending is not None and spec.ending.sources is not None
    return [*(told_to(spec, root) if on.rubric else []), *([TOLD] if sources else [])]
