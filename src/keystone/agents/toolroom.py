"""How much of every prompt an agent's tools take. Each model call reads all of their descriptions, needed or not, and a
model finds the right one less often among many."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from keystone.context.counting import prompt_chars
from keystone.core.errors import Location, Problem
from keystone.core.specs import AgentSpec, OrchestratorSpec, WorkerSpec

if TYPE_CHECKING:
    from keystone.agents.build import Builder

MANY_TOKENS = 10_000
CHARS_PER_TOKEN = 3.1
"""Of tools as a model is given them: measured on our own with a model server's tokenizer."""
FIX = ("give it fewer (`tools:`, or `tools:` under its `mcp:`), share them out among members, or let the model look "
       "them up: LangChain's ToolSearchMiddleware under `middleware:`, with `loading: dispatch`")


def crowded(name: str, tools: Sequence[Any], middleware: Sequence[Any]) -> Problem | None:
    """That an agent's tools take much room, unless it has a tool search."""
    tokens = int(prompt_chars([], tools) / CHARS_PER_TOKEN)
    if tokens <= MANY_TOKENS or any("ToolSearch" in type(m).__name__ for m in middleware):
        return None
    return Problem(code="agents.many_tools", severity="warning", location=Location(path=f"agents.{name}.tools"),
                   message=f"{name}: its {len(tools)} tools take about {round(tokens, -2):,} tokens of every model "
                           "call", fix=FIX)


def crowded_agents(team: Builder, agents: Mapping[str, AgentSpec]) -> list[Problem]:
    """The same of each agent, before any is built. The tools of an MCP server aren't known then: such an agent is
    looked at when it is built, and the log says it."""
    found: list[Problem | None] = []
    for name, spec in agents.items():
        if not isinstance(spec, WorkerSpec | OrchestratorSpec) or spec.mcp is not None:
            continue
        with suppress(Exception):  # an agent that can't be built may fail in any way: that is said elsewhere
            library = team.library(spec)
            made = [library.middleware(m) for m in (*team.middleware, *spec.middleware)]
            found.append(crowded(name, team.tools_for(spec), made))
    return [problem for problem in found if problem]
