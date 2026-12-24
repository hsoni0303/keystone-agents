"""The process that runs a task's steps (`image/step.py`), as the server sees it. The two talk in numbered files, which
works with any sandbox that can run a command and move files."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from importlib.resources import files
from typing import Any

from deepagents.backends.sandbox import BaseSandbox
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from keystone.core.errors import described
from keystone.core.fencing import without_hidden
from keystone.sandbox.config import DataTaskConfig, Profile
from keystone.sandbox.docker import HARNESS
from keystone.sandbox.life import Cause, answers, cause_of
from keystone.sandbox.shell import SandboxError

IMAGE = files("keystone.sandbox").joinpath("image")
SENT = ("step.py", "libraries.py", "marks.py")
WARM_S = 60
KILLED = "grep -q '^oom_kill [1-9]' /sys/fs/cgroup/memory.events"
"""Succeeds where the kernel has ended something in the sandbox for want of memory."""


class SandboxGoneError(SandboxError):
    """What the steps made is lost, and the sandbox with it."""

    code = "sandbox.gone"

    def __init__(self, cause: Cause, *, began: bool, said: str = "", printed: str = "") -> None:
        super().__init__("the sandbox stopped working" + (f": {said}" if said else ""))
        self.cause = cause
        self.began = began
        """What it was asked had begun."""
        self.printed = printed
        """What a step had printed until then."""


class Wanted(BaseModel):
    """What the code asks for with `fetch`."""

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    name: str = Field(pattern=r"^fetched_\d{1,9}$")


class Said(BaseModel):
    """What the process wrote. The code could have written it too, so nothing in it is taken on trust."""

    model_config = ConfigDict(extra="ignore")

    logs: str = ""
    output: str | None = None
    error: str | None = None
    answer: dict[str, Any] | None = None
    wanted: Wanted | None = None
    opened: list[str] = Field(default_factory=list)
    late: bool = Field(default=False, description="it ran out of time")
    took: float = Field(default=0, ge=0, description="seconds of its own, without those it waited for data")
    marks: dict[str, tuple[str, str]] = Field(default_factory=dict, description=(
        "of each name after the step: a mark of its value, and one that doesn't see the order of a table's rows"))
    repeated: list[Said] = Field(default_factory=list)


Answers = Callable[[Wanted, int], Awaitable[tuple[str, bytes]]]
"""The file that waiting code gets for its `fetch`, the how-manieth of one request."""


class Harness:
    def __init__(self, box: BaseSandbox, config: DataTaskConfig, profile: Profile,
                 works: Callable[[], None] = lambda: None) -> None:
        self.box = box
        self.config = config
        self.cores = max(1, math.ceil(profile.cpus))
        self.works = works
        """Called when it answers for the first time."""
        self._number = 0
        self._sent = False

    @property
    def has_answered(self) -> bool:
        return self._number > 0

    def warm(self) -> None:
        """Have the process running with all that every task needs, before there is a task."""
        self._put([*self._own(), self._request({"do": "warm"})])
        ran = self.box.execute(self._wait(WARM_S), timeout=WARM_S + 10)
        if (ran.output or "").split()[:1] != ["ready"]:
            raise SandboxError(f"the sandbox started, but Python in it does not answer: {(ran.output or '')[-300:]}",
                               fix="see that its image is the one `keystone sandbox build` makes, or made from it")
        self._answered()

    async def send(self, staged: list[tuple[str, bytes]], *, began: bool = False) -> None:
        """Put files in place. `began`: something waits for them."""
        own = [] if self._sent else self._own()
        self._sent = True
        await asyncio.to_thread(self._put, [*own, *staged], began=began)

    async def ask(self, request: dict[str, Any], seconds: float, answer: Answers | None = None) -> Said:
        """Have the process do something, for at most `seconds` between two of its messages."""
        await self.send([self._request(request)])
        fetched = 0
        while True:
            said = await self._next(seconds)
            if said.wanted is None or answer is None:
                return said
            fetched += 1
            await self.send([await answer(said.wanted, fetched)], began=True)

    def _own(self) -> list[tuple[str, bytes]]:
        return [(f"{HARNESS}/{name}", IMAGE.joinpath(name).read_bytes()) for name in SENT]

    def _request(self, request: dict[str, Any]) -> tuple[str, bytes]:
        return f"{HARNESS}/ask-{self._number}.json", json.dumps({**request, "cores": self.cores}).encode()

    def _wait(self, seconds: float) -> str:
        return f"python -I -S {HARNESS}/step.py wait {self._number} {seconds:g}"

    def _answered(self) -> None:
        self._number += 1
        self._sent = True
        self.works()
        self.works = lambda: None

    async def _next(self, seconds: float) -> Said:
        """The process's next message."""
        try:
            ran = await self.box.aexecute(self._wait(seconds), timeout=math.ceil(seconds) + 10)
        except Exception as exc:  # each provider has errors of its own for a sandbox that is gone
            raise SandboxGoneError("stopped", began=True, said=described(exc)) from exc
        state, _, message = (ran.output or "").strip().partition("\n")
        if state != "ready":
            raise await asyncio.to_thread(self._gone, state)
        said = f"{HARNESS}/say-{self._number}.json"
        self._answered()
        text: str | bytes = message
        if not message:
            (made,) = await self.box.adownload_files([said])
            if made.error and not await asyncio.to_thread(answers, self.box):
                raise SandboxGoneError("stopped", began=True, said="it stopped before its answer was read")
            text = made.content or b""
        try:
            return Said.model_validate(without_hidden(json.loads(text)))
        except (ValueError, ValidationError):
            return Said(error="the step's result could not be read")

    def _gone(self, state: str) -> SandboxGoneError:
        """What became of a process that gave no message."""
        if not answers(self.box):
            return SandboxGoneError(cause_of(self.box), began=True, said=state[-300:])
        short = state == "memory" or self._was_short(state)
        cause: Cause = "late" if state == "late" else "memory" if short else "ended"
        (made,) = self.box.download_files([f"{HARNESS}/printed"])
        text = str(without_hidden((made.content or b"").decode("utf-8", "replace"))).strip()
        return SandboxGoneError(cause, began=True, printed=text if len(text) <= self.config.max_output_chars else
                                "(what it printed before that is too long to show)")

    def _was_short(self, state: str) -> bool:
        """Whether memory ran out, where the kernel ended the command that waited for the step as well: that one then
        says nothing of its own."""
        return state not in ("late", "ended") and self.box.execute(KILLED, timeout=10).exit_code == 0

    def _put(self, staged: list[tuple[str, bytes]], *, began: bool = False) -> None:
        try:
            wrong = next((sent.error for sent in self.box.upload_files(staged) if sent.error), None)
        except Exception as exc:
            raise SandboxGoneError("stopped", began=began, said=described(exc)) from exc
        if wrong:
            raise SandboxGoneError("stopped", began=began, said=f"could not put data into it: {wrong}")
