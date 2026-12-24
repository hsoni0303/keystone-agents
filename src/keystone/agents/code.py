"""Tools that run code a model wrote, for agents to name in their spec. They live in `keystone.sandbox`; specs find
tools by name in `keystone.tools`' registry, and only this layer sees both."""

from __future__ import annotations

import shutil
from collections.abc import Mapping

from keystone.core.check import tool_not_installed, using
from keystone.core.errors import Problem
from keystone.core.specs import AgentSpec
from keystone.sandbox import SandboxConfig, data_task_tool
from keystone.tools import register_tool

CODE_TOOLS = frozenset({"data_task"})
"""Tools the `sandbox` feature switch takes away."""

register_tool("data_task")(data_task_tool)


def code_problems(agents: Mapping[str, AgentSpec], config: SandboxConfig) -> list[Problem]:
    """What running code still needs on this machine."""
    names = using("data_task", agents)
    if not names:
        return []
    found = tool_not_installed("data_task", agents, "sandbox", "smolagents")
    if config.backend == "docker" and shutil.which(config.docker.binary) is None:
        found.append(Problem(code="sandbox.not_set_up", severity="warning",
                             message=f"{names} use data_task, but '{config.docker.binary}' is not installed here",
                             fix="install Docker or Podman (sandbox.docker.binary), then run: keystone sandbox build"))
    return found
