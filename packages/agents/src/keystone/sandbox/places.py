"""The places sandboxes run in, and which of them can be used now. One that fails to start sandboxes several times in a
row is left out for a while that grows each time, with some chance in it, so that several servers don't all try again at
the same moment. It is taken back once a trial sandbox starts there and answers."""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any

from deepagents.backends.sandbox import BaseSandbox
from pydantic import BaseModel

from keystone.core.errors import KeystoneError, described
from keystone.core.plugins import ImplSpec, build_impl
from keystone.sandbox.config import FILES, ROLE, PlaceConfig, SandboxConfig
from keystone.sandbox.containers import ask_docker
from keystone.sandbox.docker import DockerSandbox
from keystone.sandbox.owner import labels, remove_left

log = logging.getLogger("keystone.sandbox")
MOST_FAILURES = 3
OUT_S, LONGEST_OUT_S, CHANCE = 30.0, 300.0, 0.25
WAKE_S = 5.0
"""Somebody who asks while every place is left out has them tried again, this often at most."""
PATIENCE_S = 120
"""A container that no server has asked for so long whether it is alive ends itself."""


class PlaceState(BaseModel):
    name: str
    most: int
    running: int
    ready: int
    starting: int
    chats: int
    out_for: float | None = None
    """Seconds until it is tried again, while it is left out."""
    why: str | None = None
    """What went wrong there last."""


class Place:
    """One place. Its numbers and its state change only under the lock of `Sandboxes`."""

    def __init__(self, given: PlaceConfig, config: SandboxConfig, project: str) -> None:
        self.name = given.name
        self.most = given.max_running or config.max_running
        self.backend = given.backend or config.backend
        self.docker = given.docker or config.docker
        self.config, self.project = config, project
        self.running = self.ready = self.starting = self.chats = 0
        self.failures = self.times_out = 0
        self.out_until: float | None = None
        self.back_since = self.tried = 0.0
        self.why: KeystoneError | None = None
        """What went wrong here last."""
        self.wake = threading.Event()

    @property
    def is_out(self) -> bool:
        return self.out_until is not None

    @property
    def room(self) -> int:
        """Tasks and spares that may still start. The sandboxes of chats stand apart: they last as long as a chat, and
        would keep every task waiting."""
        return self.most - self.running - self.ready - self.starting

    def state(self) -> PlaceState:
        left = None if self.out_until is None else max(0.0, self.out_until - time.monotonic())
        return PlaceState(name=self.name, most=self.most, running=self.running, ready=self.ready,
                          starting=self.starting, chats=self.chats, out_for=left,
                          why=self.why.message if self.why else None)

    def make(self, role: str, longer_s: int = 0) -> BaseSandbox:
        """A sandbox that has not started. `longer_s`: how much longer than its profile says it may live."""
        profile = self.config.profile(role)
        profile = profile.model_copy(update={"timeout_s": profile.timeout_s + longer_s})
        if isinstance(self.backend, ImplSpec):
            made: BaseSandbox = build_impl(self.backend, image=self.config.image(role), profile=profile)
            return made
        return DockerSandbox(self.config.image(role), profile, self.docker, patience_s=PATIENCE_S,
                             labels=labels(self.project))

    def works(self) -> None:
        """A sandbox here has answered."""
        self.failures = 0

    def failed(self, exc: BaseException) -> bool:
        """A sandbox didn't start here, or never answered; says whether the place is left out from now on."""
        self.why = exc if isinstance(exc, KeystoneError) else KeystoneError(described(exc))
        self.failures += 1
        if self.is_out or self.failures < MOST_FAILURES:
            return False
        if time.monotonic() - self.back_since > LONGEST_OUT_S:
            self.times_out = 0  # it had been well for long
        self.leave_out()
        return True

    def leave_out(self) -> float:
        """Not to be used for a while; returns its seconds."""
        self.times_out += 1
        self.tried = time.monotonic()
        seconds = min(OUT_S * self.times_out, LONGEST_OUT_S) * random.uniform(1, 1 + CHANCE)  # noqa: S311 - no secret
        self.out_until = self.tried + seconds
        return seconds

    def ask_again(self) -> None:
        """Somebody waits for it: try it soon."""
        if self.out_until is not None:
            self.out_until = min(self.out_until, max(time.monotonic(), self.tried + WAKE_S))
            self.wake.set()

    def take_back(self) -> None:
        self.out_until, self.failures, self.back_since, self.why = None, 0, time.monotonic(), None

    def missing(self) -> list[str]:
        """The images sandboxes are to be started from that are not there."""
        names = dict.fromkeys(self.config.image(role) for role in (ROLE, FILES))
        return [name for name in names if ask_docker(self.docker, "image", "inspect", name)[0]]

    def tidy(self) -> None:
        """Remove what servers of this project that crashed on this machine have left here."""
        if self.backend == "docker" and (count := remove_left(self.docker, self.project)):
            log.info("removing %d sandboxes of a server that is gone, at %s", count, self.name)


def best(places: list[Place], avoid: Place | None = None) -> Place:
    """The place with most room; another than `avoid`, where there is one. Between equals chance decides: several
    servers that share their places would else all begin with the same."""
    fits: list[tuple[Any, ...]] = [(p is not avoid, p.room - p.chats, random.random(), p) for p in places]  # noqa: S311
    chosen: Place = max(fits, key=lambda fit: fit[:3])[3]
    return chosen
