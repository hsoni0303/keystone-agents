"""A machine an agent works on. What reaches it differs (a container here, a server elsewhere); on it runs the same
`hand.py`, which works the browser and the screen. It is a Deep Agents sandbox too, so its commands and files work with
their tools."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Literal

from keystone.computer.config import ComputerConfig
from keystone.core.containers import ask_docker, not_started, sealed
from keystone.core.errors import KeystoneError
from keystone.core.shell import ShellSandbox

HAND = "/opt/keystone/hand.py"
HOME = "/home"
WORK_HOME = "/home/work"
WORK = f"{WORK_HOME}/keystone"
NET = "/run/net"
HAND_USER, WORK_USER = 1000, 1001
"""The browser and the screen belong to the first, commands and files to the second."""
START_S = 30
PICTURE_BYTES = 32_000_000
MADE = "keystone.computer.made"


class ComputerError(KeystoneError):
    """The computer can't be used now."""

    code = "computer.failed"


class ComputerRefusedError(KeystoneError):
    """The computer works, but not this: the reason is for the agent."""

    code = "computer.refused"


class Machine(ShellSandbox):
    """`start`, `stop` and `on_it` are what a machine of another kind needs; `on_it` says how a command is run there."""

    python = "/opt/keystone/venv/bin/python"
    """The Python of `image/install.sh`, which has what the hand needs."""
    hand = HAND
    work = WORK
    """The folder commands start in, and where files stay."""
    through_us = False
    """Its way to the network goes through this process (`Net`)."""
    linked = False
    """That way is a pipe we open once it runs (`hand.py link`), as it can't share a socket with us."""
    desktop = False
    """There is something to see on its screen also before a page is open."""

    def start(self) -> None:
        """Have it running, with what it held before. Called before each use: it must be quick when it runs."""
        raise NotImplementedError

    def stop(self) -> None:
        """Stop it; its files stay."""

    def remove(self) -> None:
        """Take it away with all it holds."""

    @property
    def life(self) -> str:
        """Changes when it begins anew, with nothing on it."""
        return ""

    def handed(self, to: Literal["agent", "person"]) -> None:
        """Told when the person takes it in hand and when they give it back: a machine of yours may let them do more."""

    def by_hand(self, what: str) -> list[str]:
        """What to run here to reach the hand: to `ask` it something, or to `view` the screen (VNC)."""
        return self.on_it([self.python, "-I", self.hand, what], given=True)

    async def ask(self, what: str, *, seconds: float = 120, **fields: Any) -> dict[str, Any]:
        """One request to the hand, and its answer."""
        code, out = await asyncio.to_thread(
            self.raw, self.by_hand("ask"), timeout=seconds,
            given=json.dumps({"ask": what, **fields}).encode(), most=PICTURE_BYTES)
        if code or not out:
            raise ComputerError("the computer doesn't answer", fix="try again; its files are still there")
        answer: dict[str, Any] = json.loads(out)
        if "error" in answer:
            raise ComputerRefusedError(answer["error"])
        return answer


class DockerMachine(Machine):
    """A container without a network, an owner's own. Its home is a volume: it outlives the container, and with it the
    files, the browser's sign-ins and what was installed there. A container shares the host's kernel, and the browser
    runs in it without a sandbox of its own: where strangers can send the agent, set `docker.runtime: runsc`."""

    through_us = True

    def __init__(self, owner: str, config: ComputerConfig, net: Path) -> None:
        self.config, self.net = config, net
        self.name = f"keystone-computer-{owner}"
        self.home = f"{self.name}-home"
        self.longest_s = config.command_s
        self.linked = sys.platform != "linux"
        self.desktop = config.desktop

    @property
    def id(self) -> str:
        return self.name

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return self._exec(WORK_USER, command, given=given)

    def by_hand(self, what: str) -> list[str]:
        return self._exec(HAND_USER, [self.python, "-I", self.hand, what], given=True)

    def _exec(self, user: int, command: list[str], *, given: bool = False) -> list[str]:
        place = [f"--env=HOME={WORK_HOME}", "--workdir", WORK] if user == WORK_USER else []
        return [*self.config.docker.program(), "exec", *(["--interactive"] if given else []),
                "--user", f"{user}:{user}", *place, self.name, *command]

    def _docker(self, *arguments: str) -> tuple[int, str]:
        return ask_docker(self.config.docker, *arguments)

    def command(self) -> list[str]:
        c = self.config.docker
        proxy = "http://127.0.0.1:3128"
        way = [f"--env={name}={proxy}" for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")]
        return ["--hostname", "computer", *sealed(c, c), "--init", "--shm-size", "1g",
                "--volume", f"{self.home}:{HOME}", *self._way(),
                "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g,mode=1777",  # noqa: S108 - inside the container
                "--tmpfs", f"/run/keystone:rw,nosuid,nodev,noexec,size=32m,uid={HAND_USER},mode=0700",
                "--user", f"{HAND_USER}:{HAND_USER}", "--env", f"KEYSTONE_SCREEN={self.config.screen}",
                *(["--env", "KEYSTONE_DESKTOP=1"] if self.desktop else []), *way, c.image]

    def _way(self) -> list[str]:
        """Where its way to the network begins: a folder shared with us, or one of its own that is linked to us."""
        if self.linked:
            return ["--tmpfs", f"{NET}:rw,nosuid,nodev,noexec,size=1m,uid={HAND_USER},mode=0755"]
        return ["--mount", f"type=bind,source={self.net.resolve()},target={NET}"]

    def _made(self) -> str:
        """What tells whether the container that is there was made the way it would be now."""
        inode = 0 if self.linked else self.net.stat().st_ino
        return hashlib.sha256(json.dumps([self.command(), inode]).encode()).hexdigest()[:16]

    def start(self) -> None:
        made = self._made()
        told = f'{{{{.State.Running}}}} {{{{.Image}}}} {{{{index .Config.Labels "{MADE}"}}}}'
        code, out = self._docker("inspect", "--format", told, self.name)
        running, image, label = (*out.strip().split(" ", 2), "", "", "")[:3] if not code else ("", "", "")
        if running == "true" and label == made:
            return
        if label == made and self._newest(image):
            code, out = self._docker("start", self.name)
        else:
            self._docker("rm", "--force", self.name)
            code, out = self._docker("run", "--detach", "--name", self.name, "--label", f"{MADE}={made}",
                                     *self.command())
        if code:
            raise not_started(ComputerError, "computer", self.config.docker.image, self.config.docker, out)
        self._ready()

    def _newest(self, image: str) -> bool:
        """Whether a container's image is the one its name stands for now: it may have been built again since."""
        code, out = self._docker("image", "inspect", "--format", "{{.Id}}", self.config.docker.image)
        return bool(code) or out.strip() == image

    def _ready(self) -> None:
        end = time.monotonic() + START_S
        while self.said(self._exec(HAND_USER, ["test", "-S", "/run/keystone/hand.sock"]))[0]:
            if time.monotonic() > end:
                raise ComputerError("the computer started, but its screen did not come up")
            time.sleep(0.1)

    def stop(self) -> None:
        self._docker("stop", "--time", "5", self.name)

    def remove(self) -> None:
        self._docker("rm", "--force", self.name)
        self._docker("volume", "rm", "--force", self.home)
