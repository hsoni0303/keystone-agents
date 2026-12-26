"""What every container of keystone has in common, whatever runs in it (Docker or Podman)."""

from __future__ import annotations

from typing import Protocol

from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.shell import ShellSandbox
from keystone.core.strict import Strict


class DockerConfig(Strict):
    binary: str = Field(default="docker", description="`docker`, or `podman`")
    runtime: str | None = Field(default=None, description="`runsc` (gVisor) puts a second kernel between the code and "
                                "the host: use it when people outside your team can reach the agent")

    def program(self) -> list[str]:
        """How the program is called so that it works on the machine the containers run on."""
        return [self.binary]


class Limits(Protocol):
    cpus: float
    memory_mb: int
    processes: int


def ask_docker(docker: DockerConfig, *arguments: str, timeout: float = 60) -> tuple[int, str]:
    """How a command of Docker ended, and what it said."""
    return ShellSandbox.said([*docker.program(), *arguments], timeout=timeout)


def sealed(limits: Limits, docker: DockerConfig) -> list[str]:
    """Options of `docker run`: no network, no privileges, nothing writable but what is mounted, a bounded share of
    the machine, and only an image that is here already."""
    return ["--pull", "never", "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges=true", "--cpus", f"{limits.cpus:g}",
            "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m",
            "--pids-limit", str(limits.processes), "--ulimit", "core=0", "--log-driver", "none",
            *(["--runtime", docker.runtime] if docker.runtime else [])]


def not_started(error: type[KeystoneError], kind: str, image: str, docker: DockerConfig, said: str) -> KeystoneError:
    """Why a container didn't start, from what Docker said. `kind`: `sandbox` or `computer`, as in
    `keystone <kind> build`."""
    if any(words in said.lower() for words in ("no such image", "image not known", "unable to find image")):
        return error(f"the {kind} image '{image}' is not on this machine", fix=f"build it with: keystone {kind} build")
    return error(f"the {kind} did not start: {said.strip()[-300:]}", fix=f"check that `{docker.binary}` works")
