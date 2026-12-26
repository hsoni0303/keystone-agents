"""The computer of agents that ask for one (`computer: [browser, terminal, screen]`): its tools, and what it still needs
on this machine."""

from __future__ import annotations

import shutil
from collections.abc import Mapping

from langchain_core.tools import BaseTool

from keystone.computer import ComputerConfig, Computers, computer_tools
from keystone.computer.ready import places
from keystone.core.errors import Problem
from keystone.core.features import Features
from keystone.core.specs import AgentSpec


def parts_of(spec: AgentSpec, on: Features) -> list[str]:
    """The parts of a computer the agent has, after the switches."""
    return [part for part in spec.computer if getattr(on, part)]


def tools_on(computers: Computers | None, spec: AgentSpec, on: Features) -> list[BaseTool]:
    parts = parts_of(spec, on)
    if computers is None or not parts:
        return []
    return computer_tools(computers, parts, can_ask=on.approvals and on.ask_user and spec.ask_user is not False)


def used_parts(spec: AgentSpec, on: Features) -> set[str]:
    """Those parts, and what Deep Agents' file tools use of it."""
    files = spec.filesystem
    shell = files is not None and files.backend == "computer" and on.terminal
    return {*parts_of(spec, on), *(["terminal"] if shell else [])}


def computer_problems(agents: Mapping[str, AgentSpec], config: ComputerConfig, features: Features) -> list[Problem]:
    names = ", ".join(sorted(n for n, s in agents.items() if used_parts(s, features.merged(s.features))))
    if names and config.machine == "ssh" and shutil.which(config.ssh.program) is None:
        return [Problem(code="computer.not_set_up", severity="warning",
                        message=f"{names} use a computer, but '{config.ssh.program}' is not installed here",
                        fix="install the OpenSSH client (computer.ssh.program)")]
    if names and config.machine == "ready" and not places(config):
        return [Problem(code="computer.not_set_up", severity="warning",
                        message=f"{names} use a computer, but none stands ready in {config.ready.folder}",
                        fix="start them with the file that `keystone computer compose` prints, and run keystone in a "
                            "container that sees their folders (computer.ready.folder)")]
    if names and config.machine == "docker" and shutil.which(config.docker.binary) is None:
        return [Problem(code="computer.not_set_up", severity="warning",
                        message=f"{names} use a computer, but '{config.docker.binary}' is not installed here",
                        fix="install Docker or Podman (computer.docker.binary), then run: keystone computer build")]
    return []
