"""A server the project was given, as an agent's computer: reached with the OpenSSH client of this machine, so its keys,
its known hosts and its `~/.ssh/config` count. `image/install.sh` makes a server ready."""

from __future__ import annotations

import hashlib
import select
import shlex
import shutil
import subprocess
import tempfile
from importlib.resources import files
from pathlib import Path

from keystone.computer.config import ComputerConfig
from keystone.computer.machine import START_S, ComputerError, ComputerRefusedError, Machine
from keystone.core.shell import SandboxError

KEPT = ".keystone"
"""In the browser's home: the hand, the way to the network, and whose computer this is."""
FOLDER = "keystone"
"""In the home of the account for commands: the agent's files."""
UNREACHED = 255
PROGRAMS = ("hand.py", "browser.py", "screen.py", "link.py", "dock.tint2rc")
"""What runs there: the first uses the others."""
_WHOSE = f"mkdir -p -m 700 {KEPT} && cat {KEPT}/owner 2>/dev/null"
_CLAIM = f"(set -C; echo \"$0\" > {KEPT}/owner) 2>/dev/null; cat {KEPT}/owner"
_RUNS = f"grep -qs hand.py /proc/$(cat {KEPT}/pid)/cmdline"
_END = (f"if {_RUNS}; then kill -TERM -$(cat {KEPT}/pid); for i in $(seq 50); do {_RUNS} || break; sleep .1; done; fi; "
        f"rm -f {KEPT}/pid")
_BEGIN = (f"mkdir -p -m 700 {KEPT}/run && rm -f {KEPT}/run/hand.sock && "
          f"{{ setsid nohup env \"$@\" {KEPT}/hand.py serve > {KEPT}/log 2>&1 < /dev/null & echo $! > {KEPT}/pid; }}; "
          f"for i in $(seq {START_S * 10}); do test -S {KEPT}/run/hand.sock && echo \"$0\" > {KEPT}/made && exit 0; "
          f"sleep .1; done; tail -c 300 {KEPT}/log; exit 1")


class SshMachine(Machine):
    """One of the servers given. It belongs to the first person who needs one, which is written down on the server, and
    stays theirs: what a command left outside the agent's folder nobody can find for sure. To give it to somebody else,
    make the server new.

    Its browser reaches the network through keystone, as a container's does. Its commands reach what the server
    reaches: that is for the server's own firewall."""

    through_us = True

    def __init__(self, owner: str, config: ComputerConfig, net: Path) -> None:
        self.owner, self.config, self.net = owner, config, net
        self.longest_s = config.command_s
        self.desktop = config.desktop
        self.host = ""
        self._home = ""
        self._calls = ""
        """Where the client keeps its open connections, so that a command needn't sign in anew."""
        self._line: subprocess.Popen[bytes] | None = None
        """The connection that brings the browser's way to the network there."""

    @property
    def id(self) -> str:
        return self.host or "a server"

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        there = f"cd {FOLDER} && exec {shlex.join(command)}"
        return self._ssh(self.config.ssh.user, there, given=given)

    def by_hand(self, what: str) -> list[str]:
        return self._ssh(self.config.ssh.browser_user, shlex.join(
            ["env", *self._settings(), self.python, "-I", f"{KEPT}/hand.py", what]), given=True)

    def _settings(self) -> list[str]:
        return [f"KEYSTONE_RUN={self._home}/{KEPT}/run", f"KEYSTONE_NET={self._home}/{KEPT}/run/net.sock",
                f"KEYSTONE_SAVED={self.work}/Downloads", f"KEYSTONE_SCREEN={self.config.screen}",
                f"KEYSTONE_WORK={self.work}", *(["KEYSTONE_DESKTOP=1"] if self.desktop else []),
                "PLAYWRIGHT_BROWSERS_PATH=/opt/browsers"]

    def _ssh(self, user: str, command: str, *, given: bool = False, alone: tuple[str, ...] = (),
             host: str = "") -> list[str]:
        """`alone`: options of a connection that no other command shares."""
        c = self.config.ssh
        self._calls = self._calls or tempfile.mkdtemp(prefix="keystone-")
        shared = ("-o", "ControlMaster=auto", "-o", f"ControlPath={self._calls}/%C", "-o", "ControlPersist=60")
        name, _, port = (host or self.host).rpartition(":")
        if not port.isdigit():
            name, port = host or self.host, ""
        return [c.program, "-T", "-a", "-x", *([] if given else ["-n"]), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10",
                "-o", "ServerAliveInterval=15", *(alone or shared),
                *(["-i", c.key, "-o", "IdentitiesOnly=yes"] if c.key else []),
                *(["-o", f"UserKnownHostsFile={c.known_hosts}"] if c.known_hosts else []),
                *(["-p", port] if port else []), "-l", user, "--", name.strip("[]"), command]

    def _there(self, script: str, *arguments: str, user: str = "", given: bytes | None = None,
               host: str = "") -> tuple[int, str]:
        """Run a script of ours there: as the browser's account unless told otherwise."""
        command = self._ssh(user or self.config.ssh.browser_user, shlex.join(["sh", "-c", script, *arguments]),
                            given=given is not None, host=host)
        code, out = self.said(command, given=given, timeout=START_S + 30)
        if code == UNREACHED:
            unknown = "Host key verification failed" in out or "host key is known" in out
            raise ComputerError(f"{host or self.host} can't be reached: {out.strip()[-300:]}", fix=(
                "check the server's key, then add it to your known hosts (ssh-keyscan)" if unknown else
                "try `ssh` to it from this machine, with the same account and key"))
        return code, out

    def start(self) -> None:
        self.host = self.host or self._mine()
        programs = {name: files("keystone.computer").joinpath("image", name).read_bytes() for name in PROGRAMS}
        made = hashlib.sha256(b"".join(programs.values()) + self.config.screen.encode()).hexdigest()[:16]
        runs = not self._there(f"{_RUNS} && test \"$(cat {KEPT}/made)\" = \"$0\"", made)[0]
        if runs and self._line is not None and self._line.poll() is None:
            return
        self._home = self._there("pwd")[1].strip()
        code, out = self._there(f"cd {FOLDER} && test -d Downloads && pwd", user=self.config.ssh.user)
        if code:
            raise ComputerError(f"{self.host} is not made ready for an agent: {out.strip()[-200:]}",
                                fix="run the script there that `keystone computer setup` prints")
        self.work = out.strip()
        self._join_net()
        if not runs:
            self._there(_END)
            for name, program in programs.items():
                self._there(f"cat > {KEPT}/{name}", given=program)
            code, out = self._there(_BEGIN, made, *self._settings(), self.python, "-I")
            if code:
                raise ComputerError(f"the screen of {self.host} did not come up: {out.strip()[-300:]}",
                                    fix="run the script there that `keystone computer setup` prints")

    def _mine(self) -> str:
        """The server that is this person's; else one that is nobody's yet."""
        held = self._held()
        for host in held.get(self.owner, []):
            return host
        for host in held.get("", []):
            if self._there(_CLAIM, self.owner, host=host)[1].strip() == self.owner:
                return host
        raise ComputerRefusedError("every server given for agents belongs to somebody else already")

    def _held(self) -> dict[str, list[str]]:
        """The servers of each owner; of "", those that are nobody's. One that can't be reached is an error: it may be
        this person's, with their files on it."""
        held: dict[str, list[str]] = {}
        for host in self.config.ssh.servers:
            held.setdefault(self._there(_WHOSE, host=host)[1].strip(), []).append(host)
        return held

    def _join_net(self) -> None:
        """Bring keystone's socket there. The connection ends with this process: it waits for what we never send."""
        self._leave_net()
        far = f"{self._home}/{KEPT}/run/net.sock"
        self._there(f"mkdir -p -m 700 {KEPT}/run && rm -f \"$0\"", far)
        # from its folder: the path of a socket may have 107 characters only
        command = self._ssh(self.config.ssh.browser_user, "echo joined; exec cat", given=True, alone=(
            "-o", "ControlPath=none", "-o", "ExitOnForwardFailure=yes", "-R", f"{far}:./net.sock"))
        try:
            self._line = subprocess.Popen(command, cwd=self.net, stdin=subprocess.PIPE,  # noqa: S603 - as in shell.py
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except FileNotFoundError as exc:
            raise SandboxError(f"'{command[0]}' is not installed here", fix="install the OpenSSH client") from exc
        out = self._line.stdout
        if out is None or not select.select([out], [], [], START_S)[0] or out.readline() != b"joined\n":
            self._leave_net()
            raise ComputerError(f"{self.host} doesn't let keystone bring its network there",
                                fix="allow it in the server's sshd_config: AllowStreamLocalForwarding yes")

    def _leave_net(self) -> None:
        if self._line is not None:
            self._line.kill()
            self._line.communicate()
            self._line = None

    def stop(self) -> None:
        """End the browser and the screen. The server itself goes on: it isn't ours to stop."""
        if self.host:
            try:
                self._there(_END)
            finally:
                self._leave_net()
                for user in (self.config.ssh.user, self.config.ssh.browser_user):
                    self.said(self._ssh(user, "", alone=("-o", f"ControlPath={self._calls}/%C", "-O", "exit")))
                shutil.rmtree(self._calls, ignore_errors=True)
                self._calls = ""

    def remove(self) -> None:
        """Take away the agent's files and the browser with its sign-ins. The server stays this person's."""
        self.host = self.host or next(iter(self._held().get(self.owner, [])), "")
        if not self.host:
            return
        self._there(_END)
        self._there(f"rm -rf .browser {KEPT}/run {KEPT}/*.py {KEPT}/__pycache__ {KEPT}/log {KEPT}/made; "
                    "test -z \"$0\" || find \"$0/Downloads\" -mindepth 1 -delete", self._place())
        self._there(f"find {FOLDER} -mindepth 1 ! -path {FOLDER}/Downloads -delete", user=self.config.ssh.user)
        self.stop()

    def _place(self) -> str:
        return self._there(f"cd {FOLDER} 2>/dev/null && pwd", user=self.config.ssh.user)[1].strip()
