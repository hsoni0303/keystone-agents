"""What stands between the host and code a model wrote, once people sign in: a plain container shares the host's kernel,
so a hole in that kernel is a way out of it."""

from __future__ import annotations

from collections.abc import Mapping

from keystone.agents.machines import used_parts
from keystone.computer import ComputerConfig
from keystone.core.errors import Location, Problem
from keystone.core.features import Features
from keystone.core.project import Project
from keystone.core.specs import AgentSpec
from keystone.sandbox import SandboxConfig


def wall_problems(agents: Mapping[str, AgentSpec], project: Project | None, features: Features,
                  sandbox: SandboxConfig, computer: ComputerConfig) -> list[Problem]:
    """The containers without a second kernel, for a project whose people sign in. With `dev` nobody does yet; with
    any `runtime` written down, the plain one too, somebody has decided."""
    server = project.sections.get("server") if project else None
    if server is None or server.auth == "dev":
        return []
    on = {name: features.merged(spec.features) for name, spec in agents.items()}
    coding = [name for name, spec in agents.items() if on[name].sandbox and _runs_code(spec)]
    using = [name for name, spec in agents.items() if used_parts(spec, on[name])]
    found = [_plain(coding, "run code", path) for path in _plain_places(sandbox)] if coding else []
    if using and computer.machine == "docker" and computer.docker.runtime is None:
        found.append(_plain(using, "use a computer", "computer.docker.runtime"))
    return found


def _runs_code(spec: AgentSpec) -> bool:
    return "data_task" in spec.tool_names() or (spec.filesystem is not None and spec.filesystem.backend == "sandbox")


def _plain_places(config: SandboxConfig) -> list[str]:
    """Where `runtime` is missing: once for all places that take the general setting, and at each with its own."""
    missing = []
    for at, place in enumerate(config.placed()):
        if (place.backend or config.backend) == "docker" and (place.docker or config.docker).runtime is None:
            missing.append(f"sandbox.places.{at}.docker.runtime" if place.docker else "sandbox.docker.runtime")
    return list(dict.fromkeys(missing))


def _plain(names: list[str], do: str, path: str) -> Problem:
    return Problem(
        code="containers.plain", severity="warning",
        message=f"people sign in here, and {', '.join(sorted(names))} {do} in a plain container, which shares the "
                "host's kernel",
        fix=f"if people outside your team can sign in, install gVisor and set {path}: runsc; if not, name the "
            "plain one (runc; with Podman often crun), and this is not said again",
        location=Location(path=path))
