"""Every problem with a project's agents, found at once: what the specs say, and what each area needs of them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from keystone.agents.code import code_problems
from keystone.agents.elsewhere import remote_problems
from keystone.agents.library import library_problems
from keystone.agents.machines import computer_problems
from keystone.agents.making import artifact_problems
from keystone.agents.requests import request_problems
from keystone.agents.research import research_problems
from keystone.agents.rubric import rubric_problems
from keystone.agents.slow import slow_problems
from keystone.agents.spending import spending_problems
from keystone.agents.toolroom import crowded_agents
from keystone.agents.toolset import FEATURE_TOOLS
from keystone.agents.walls import wall_problems
from keystone.core.check import Known, Locate, check_agents
from keystone.core.errors import Location, Problem
from keystone.core.specs import AgentSpec
from keystone.mcp.problems import mcp_problems
from keystone.rag import knowledge_problems
from keystone.tools import (
    TOOLS,
    file_problems,
    web_problems,
)
from keystone.verify import CHECKS

if TYPE_CHECKING:
    from keystone.agents.keystone import Keystone


def agent_problems(ks: Keystone, agents: Mapping[str, AgentSpec], locate: Locate | None = None) -> list[Problem]:
    """What is wrong with these agents in this project: with each area's own look at them."""
    found = check_agents(dict(agents), ks.entry, _known(ks), locate)
    found += web_problems(agents, ks.web_search) + file_problems(agents)
    found += code_problems(agents, ks.data_tasks.config)
    found += computer_problems(agents, ks.computers.config, ks.features)
    found += wall_problems(agents, ks.project, ks.features, ks.data_tasks.config, ks.computers.config)
    found += rubric_problems(agents, ks.builder.root)
    found += slow_problems(agents, ks.builder.defined_tools)
    found += research_problems(agents, ks.web_search is not None, ks.knowledge)
    found += artifact_problems(agents, ks.artifacts.config) + knowledge_problems(agents, ks.knowledge)
    found += mcp_problems(agents, ks.mcp)
    found += request_problems(agents, ks.pack, ks.features)
    found += spending_problems(agents, ks.spending, getattr(ks.models, "default", None), _tool_models(ks))
    found += _memory_problems(ks, agents) + remote_problems(ks, agents, locate)
    return found + library_problems(agents, ks.pack, ks.builder.root) + crowded_agents(ks.builder, agents)


def _known(ks: Keystone) -> Known:
    names = set(ks.models.names())
    tools = {*TOOLS.names(), *FEATURE_TOOLS, *ks.builder.defined_tools}
    return Known(tools=tools, models=names or None, root=ks.builder.root, mcp_servers=set(ks.mcp.servers),
                 checks=set(CHECKS.names()))


def _tool_models(ks: Keystone) -> list[str]:
    """The models set for the work of single tools."""
    own = (ks.data_tasks.config.data_task.model, ks.artifacts.config.model,
           ks.attachments.config.pictures.model)
    return [name for name in own if name]


def _memory_problems(ks: Keystone, agents: Mapping[str, AgentSpec]) -> list[Problem]:
    there = ", ".join(ks.memory.kinds) or "none: add `memory:`"
    return [Problem(code="agents.unknown_memory", message=f"{name}: there is no kind of memory '{kind}'",
                    fix=f"there are: {there}", location=Location(path=f"agents.{name}.memory"))
            for name, spec in agents.items() for kind in spec.memory or [] if kind not in ks.memory.kinds]
