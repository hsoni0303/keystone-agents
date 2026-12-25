"""Whose a container is: every one carries the project it was started for and the process that started it. So a server
that starts can tell what one that crashed has left on this machine from what others still use."""

from __future__ import annotations

import hashlib
import os
import socket
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

from keystone.sandbox.config import DockerConfig
from keystone.sandbox.containers import ask_docker
from keystone.sandbox.shell import SandboxError

SANDBOX, PROJECT, SERVER = "keystone.sandbox", "keystone.project", "keystone.server"
"""The labels of a container: that it is a sandbox, for which project, and of which server."""


class Container(NamedTuple):
    name: str
    project: str
    server: str


def project_id(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:12]


def _born(pid: int) -> str:
    """When a process started, which tells it from a later one with the same number; empty where that can't be told."""
    with suppress(OSError):
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]
    return ""


def _machine() -> str:
    """This machine, and in it this container: elsewhere the same process number is another process."""
    space = ""
    with suppress(OSError):
        space = os.readlink("/proc/self/ns/pid")
    return hashlib.sha256(f"{socket.gethostname()} {space}".encode()).hexdigest()[:12]


def this_server() -> str:
    return f"{_machine()}.{os.getpid()}.{_born(os.getpid())}"


def is_gone(server: str) -> bool:
    """Whether the process that this names has ended. One on another machine can't be asked, so it counts as there."""
    machine, _, rest = server.partition(".")
    number, _, born = rest.partition(".")
    if machine != _machine() or not number.isdigit():
        return False
    try:
        os.kill(int(number), 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return _born(int(number)) != born


def labels(project: str) -> dict[str, str]:
    """What a sandbox that this server starts for a project carries."""
    return {PROJECT: project, SERVER: this_server()}


def containers(docker: DockerConfig) -> list[Container]:
    """Every sandbox there is, whoever started it."""
    code, out = ask_docker(docker, "ps", "--all", "--filter", f"label={SANDBOX}", "--format",
                           f'{{{{.Names}}}}\t{{{{.Label "{PROJECT}"}}}}\t{{{{.Label "{SERVER}"}}}}')
    if code:
        raise SandboxError(f"Docker does not answer: {out.strip()[-300:]}")
    return [Container(*line.split("\t")) for line in out.splitlines() if line.count("\t") == 2]


def remove_left(docker: DockerConfig, project: str) -> int:
    """Remove what servers of this project that crashed on this machine have left; returns how many there were."""
    left = [one.name for one in containers(docker) if one.project == project and is_gone(one.server)]
    if left:
        ask_docker(docker, "rm", "--force", *left)
    return len(left)
