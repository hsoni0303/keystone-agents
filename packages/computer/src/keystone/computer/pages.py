"""A browser that opens a page nobody vouches for, to see whether it works (`artifacts.browser: docker`). It is the one
of the computer's image, in a container of its own that is gone afterwards: never the computer of a person, whose
browser holds their sign-ins."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from importlib import resources

from pydantic import BaseModel, Field, TypeAdapter

from keystone.computer.config import ContainerConfig
from keystone.computer.machine import HAND_USER, ComputerError, Machine
from keystone.core.containers import not_started, sealed
from keystone.core.shell import ShellSandbox

LONGEST_S = 90
MOST_AT_ONCE = 2
MOST_SAID = 64_000_000


class Failure(BaseModel):
    message: str
    line: int | None = None
    """Of what stands in the page's frame."""


class Seen(BaseModel):
    """What came of opening a page and using its fields and buttons."""

    errors: list[Failure] = Field(default_factory=list)
    lines: list[str] = Field(default_factory=list)
    """Every line a reader saw, a table's cells each by itself."""


_SEEN = TypeAdapter(list[Seen])


class PageBrowser:
    def __init__(self, docker: ContainerConfig | None = None) -> None:
        self.docker = docker or ContainerConfig()
        self._room = asyncio.Semaphore(MOST_AT_ONCE)

    async def open(self, pages: Sequence[str]) -> list[Seen]:
        given = json.dumps({"pages": list(pages)}).encode()
        async with self._room:
            code, out = await asyncio.to_thread(ShellSandbox.raw, self._command(), given=given, timeout=LONGEST_S,
                                                most=MOST_SAID, errors=True)
        if code:
            raise not_started(ComputerError, "computer", self.docker.image, self.docker, out.decode(errors="replace"))
        return _SEEN.validate_json(out.splitlines()[-1])

    def _command(self) -> list[str]:
        script = (resources.files("keystone.computer") / "image" / "look.py").read_text("utf-8")
        return [*self.docker.program(), "run", "--rm", "--interactive", *sealed(self.docker, self.docker), "--init",
                "--shm-size", "1g", "--tmpfs", "/tmp:rw,nosuid,nodev,size=512m,mode=1777",  # noqa: S108
                "--user", f"{HAND_USER}:{HAND_USER}", "--env", "HOME=/tmp", self.docker.image,
                Machine.python, "-I", "-c", script]
