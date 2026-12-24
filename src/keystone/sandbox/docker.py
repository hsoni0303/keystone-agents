"""A sandbox in a container (Docker or Podman): no network, no privileges, nothing writable but folders in memory.
It is a Deep Agents sandbox, so `execute` and the file tools of Deep Agents work on it too.

A container shares the host's kernel. Where strangers can reach the agent, set `docker.runtime: runsc` (gVisor)."""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from types import TracebackType
from typing import Self

from keystone.sandbox.config import Profile, SandboxDocker
from keystone.sandbox.containers import ask_docker, not_started, sealed
from keystone.sandbox.owner import SANDBOX
from keystone.sandbox.shell import SandboxError, ShellSandbox

WORK = "/work"
HARNESS = "/harness"
"""keystone's own folder in the sandbox: a disk filled by the code leaves room here."""
TMP = "/tmp"  # noqa: S108 - inside the container
NOBODY = "65534:65534"
START_S, ANSWER_S = 30, 10
ALIVE = f"{HARNESS}/alive"
WAIT = f"""
import os, signal, sys, time
signal.signal(signal.SIGCHLD, signal.SIG_IGN)
left, patience = map(int, sys.argv[1:])
seen = quiet = 0
while left > 0 and (not patience or quiet < patience):
    time.sleep(min(left, 5))
    left, quiet = left - 5, quiet + 5
    try:
        now = os.stat("{ALIVE}").st_mtime_ns
    except OSError:
        now = seen
    if now != seen:
        seen, quiet = now, 0
"""
"""The first process of the container: it only waits, until its time is over or, with `patience`, until nobody has asked
for so many seconds whether it is alive. So a server that crashed leaves nothing behind, wherever its sandboxes ran."""


class DockerSandbox(ShellSandbox):
    """One container. Use it as a context manager: leaving removes it."""

    def __init__(self, image: str, profile: Profile | None = None, docker: SandboxDocker | None = None, *,
                 labels: Mapping[str, str] | None = None, patience_s: int = 0) -> None:
        self.image = image
        self.profile = profile or Profile()
        self.docker = docker or SandboxDocker()
        self.labels = {SANDBOX: "1", **(labels or {})}
        self.patience_s = patience_s
        """It ends by itself when `alive` was not called for so long; 0: only when its time is over."""
        self.longest_s = self.profile.timeout_s
        self.name = f"keystone-{uuid.uuid4().hex[:16]}"

    @property
    def id(self) -> str:
        return self.name

    def command(self) -> list[str]:
        """What starts the container. Its first process only waits; with CHLD ignored the kernel clears away whatever
        the code leaves behind."""
        p = self.profile
        options = "rw,nosuid,nodev,noexec,mode=1777"
        return ["run", "--detach", "--rm", "--name", self.name,
                *(f"--label={name}={value}" for name, value in self.labels.items()),
                "--hostname", "sandbox", *sealed(p, self.docker), "--ulimit", "nofile=1024:1024",
                "--tmpfs", f"{WORK}:{options},size={p.disk_mb}m", "--tmpfs", f"{HARNESS}:{options},size={p.disk_mb}m",
                "--tmpfs", f"{TMP}:{options},size=64m",
                "--user", NOBODY, "--env", f"HOME={WORK}", "--workdir", WORK,
                self.image, "python", "-I", "-S", "-c", WAIT, str(p.timeout_s), str(self.patience_s)]

    def __enter__(self) -> Self:
        self.began = time.time()
        code, out = self._docker(*self.command())
        if code:
            self.close()  # one that is slow to start may still come
            raise not_started(SandboxError, "sandbox", self.image, self.docker, out)
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        self._docker("rm", "--force", self.name)

    def alive(self) -> bool:
        """Whether it still answers. Asking keeps it from ending itself (`patience_s`)."""
        return self.said(self.on_it(["touch", ALIVE]), timeout=ANSWER_S)[0] == 0

    def ran_out_of_memory(self) -> bool:
        """Whether the kernel ended this container for using more memory than it may. Docker is asked what it saw
        happen, which it knows a moment later; the container itself is gone by then."""
        for _ in range(10):
            code, out = self._docker(
                "events", "--since", f"{self.began - 5:.9f}", "--until", f"{time.time():.9f}",
                "--format", "{{.Action}}",
                *(f"--filter={what}" for what in (f"container={self.name}", "event=oom", "event=kill", "event=die")))
            why = [what for what in out.split() if what != "die"]
            if code or why:  # that it ended may be known before why it did
                break
            time.sleep(0.1)
        return not code and why[-1:] == ["oom"]

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return [*self.docker.program(), "exec", *(["--interactive"] if given else []), self.name, *command]

    def _docker(self, *arguments: str) -> tuple[int, str]:
        return ask_docker(self.docker, *arguments, timeout=START_S)
