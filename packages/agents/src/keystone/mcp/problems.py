"""What is wrong with the MCP servers that are programs, found before the first question starts one."""

from __future__ import annotations

import shutil
from collections.abc import Mapping

from keystone.core.errors import Problem, setting_problem
from keystone.core.specs import AgentSpec
from keystone.mcp.client import McpClient


def mcp_problems(agents: Mapping[str, AgentSpec], client: McpClient) -> list[Problem]:
    """Only of programs that an agent uses. One that isn't here is a warning: a project can be worked on where it isn't
    installed."""
    found = []
    programs = {name: config for name, config in client.servers.items() if config.command}
    bound = {name: spec.mcp for name, spec in agents.items() if spec.mcp and spec.mcp.server in programs}
    for name in sorted({binding.server for binding in bound.values()}):
        config = programs[name]
        folder = client.root / (config.cwd or "")
        command = config.command or ""
        command = str(folder / command) if "/" in command else command
        if not folder.is_dir():
            found.append(setting_problem(f"mcp.{name}.cwd", f"there is no folder {folder}",
                                         "name one that is there, from the project's folder on"))
        elif shutil.which(command, path=config.env.get("PATH")) is None:
            found.append(setting_problem(f"mcp.{name}.command", f"there is no program '{command}' here",
                                         "install it, or give its whole path: until then its agents work without it",
                                         severity="warning"))
    return found + [setting_problem(f"agents.{name}.mcp", "a server that is a program isn't told of `scopes`, so they "
                                    "would limit nothing", "name the tools the agent may have under `tools`")
                    for name, binding in bound.items() if binding.scopes]
