"""One of the containers that stand ready (`machine: ready`), seen from inside: it is given to one person, runs what
keystone asks for them, and ends when it is given back, so that the next one finds an empty container. It uses nothing
of keystone; keystone runs the same file for its end.

`place.py serve [program …]` is the container's first process, with a program that has to run beside it, if any.
`place.py on <socket> <born> <command …>` runs a command there from outside, as `docker exec` would.

What a command leaves behind runs under the same account as this process, and could put a socket of its own in our
place to be taken for the next container. So the container is given away once in its life, over a connection that only
its first process holds: when that ends, the kernel has ended everything else in here too."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

SOCKET = Path(os.environ.get("KEYSTONE_PLACE", "/run/place/place.sock"))
WORK = Path(os.environ.get("KEYSTONE_WORK", "/home/work/keystone"))
HEAD = struct.Struct(">BI")
INPUT, INPUT_ENDS, OUTPUT, ERRORS, ENDED = range(5)
PIECE = 65_536
LONGEST = 1_048_576
REFUSED = 125
"""How `on` ends when the place is no longer the one it was, as `docker exec` does."""
FIRST_TO_GO = ["sh", "-c", 'echo 1000 > /proc/self/oom_score_adj; exec "$@"', "sh"]
"""When memory runs out, the kernel ends the command and not the process that looks after it."""
NOT_DUMPABLE = 4
LOOK_EVERY_S = 1.0


async def _send(writer: asyncio.StreamWriter, kind: int, data: bytes = b"") -> None:
    writer.write(HEAD.pack(kind, len(data)) + data)
    await writer.drain()


class Place:
    def __init__(self, *, alone: bool) -> None:
        self.born = secrets.token_hex(8)
        """Which life of the container this is: a command meant for another one is not run."""
        self.alone = alone and os.getpid() == 1
        """Nothing but commands runs here, so whatever they leave behind can be ended."""
        self.given, self.over = False, asyncio.Event()
        self.running: set[int] = set()

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(OSError, ValueError, KeyError, asyncio.IncompleteReadError):
            asked = json.loads(await reader.readline())
            refused = "it is taken" if asked["do"] == "take" and self.given else \
                "it is another one by now" if asked["do"] == "run" and asked["born"] != self.born else None
            writer.write(json.dumps({"error": refused} if refused else {"born": self.born}).encode() + b"\n")
            if refused is None and asked["do"] == "take":
                self.given = True
                while await reader.read(PIECE):
                    pass
                self.over.set()
                return
            if refused is None:
                await self.run(asked["command"], reader, writer)
        writer.close()

    async def run(self, command: list[str], reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Until the command ends or whoever asked for it goes away. Then what it started is ended as well."""
        try:
            process = subprocess.Popen([*FIRST_TO_GO, *command], stdin=subprocess.PIPE,  # noqa: S603, ASYNC220
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        except OSError as exc:  # another command has used up all processes
            await _send(writer, ERRORS, f"it could not be started: {exc.strerror}\n".encode())
            await _send(writer, ENDED, struct.pack(">i", REFUSED))
            return
        self.running.add(process.pid)
        loop, ended, handle = asyncio.get_running_loop(), asyncio.Event(), os.pidfd_open(process.pid)
        loop.add_reader(handle, ended.set)
        told = [asyncio.create_task(self._told(pipe, kind, writer))
                for pipe, kind in ((process.stdout, OUTPUT), (process.stderr, ERRORS))]
        gone = asyncio.create_task(self._given(reader, process))
        await asyncio.wait([asyncio.create_task(ended.wait()), gone], return_when=asyncio.FIRST_COMPLETED)
        loop.remove_reader(handle)
        os.close(handle)
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        self.running.discard(process.pid)
        if self.alone and not self.running:
            with suppress(ProcessLookupError):
                os.kill(-1, signal.SIGKILL)  # all but this one
        code = process.wait()
        end = loop.time() + LOOK_EVERY_S
        while self.reap() and self.alone and not self.running and loop.time() < end:  # noqa: ASYNC110
            await asyncio.sleep(0.01)  # else the next command finds no process free
        await asyncio.wait(told, timeout=LOOK_EVERY_S)  # one that went off by itself may still hold the pipe
        for task in (*told, gone):
            task.cancel()
        with suppress(OSError):
            await _send(writer, ENDED, struct.pack(">i", 128 - code if code < 0 else code))

    @staticmethod
    async def _told(pipe: Any, kind: int, writer: asyncio.StreamWriter) -> None:
        reader = asyncio.StreamReader()
        way, _ = await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), pipe)
        try:
            while data := await reader.read(PIECE):
                await _send(writer, kind, data)
        except OSError:
            pass
        finally:
            way.close()

    @staticmethod
    async def _given(reader: asyncio.StreamReader, process: subprocess.Popen[bytes]) -> None:
        """Pass on what the command reads. It returns when nobody is there any more."""
        way, protocol = await asyncio.get_running_loop().connect_write_pipe(
            asyncio.streams.FlowControlMixin, process.stdin)
        writer = asyncio.StreamWriter(way, protocol, None, asyncio.get_running_loop())
        with suppress(OSError, asyncio.IncompleteReadError):
            while True:
                kind, size = HEAD.unpack(await reader.readexactly(HEAD.size))
                data = await reader.readexactly(size)
                if kind == INPUT_ENDS:
                    writer.close()
                elif not writer.is_closing():
                    writer.write(data)
                    with suppress(OSError):  # it reads no more; it may still say something
                        await writer.drain()

    def reap(self) -> bool:
        """Processes whose parent is gone are left to the first process of a container. Whether there are any more."""
        try:
            while (dead := os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)) is not None \
                    and dead.si_pid not in self.running:
                os.waitpid(dead.si_pid, os.WNOHANG)
        except ChildProcessError:
            return False
        return True


async def serve(command: list[str]) -> None:
    ctypes.CDLL(None).prctl(NOT_DUMPABLE, 0, 0, 0, 0)  # a command can't look into this process, or take what it holds
    for left in SOCKET.parent.iterdir():
        shutil.rmtree(left) if left.is_dir() and not left.is_symlink() else left.unlink()
    (WORK / "Downloads").mkdir(parents=True, exist_ok=True)
    os.chdir(WORK)
    place = Place(alone=not command)
    beside = subprocess.Popen(command) if command else None  # noqa: S603, ASYNC220
    place.running |= {beside.pid} if beside else set()
    await asyncio.start_unix_server(place.serve, SOCKET, limit=LONGEST)
    SOCKET.chmod(0o666)  # noqa: ASYNC240 - nothing else runs yet
    for sign in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sign, place.over.set)
    while not place.over.is_set() and (beside is None or beside.poll() is None):
        place.reap()
        with suppress(TimeoutError):
            await asyncio.wait_for(place.over.wait(), LOOK_EVERY_S)
    if os.getpid() == 1:
        with suppress(ProcessLookupError):
            os.kill(-1, signal.SIGKILL)
    os._exit(0)


def on(there: str, born: str, *command: str) -> int:
    """Run a command in the place, with this process's input and output."""
    line = socket.socket(socket.AF_UNIX)
    line.connect(there)
    line.sendall(json.dumps({"do": "run", "born": born, "command": command}).encode() + b"\n")
    far = line.makefile("rb")
    answer = json.loads(far.readline() or b'{"error": "it is gone"}')
    if "error" in answer:
        sys.stderr.write(f"{answer['error']}\n")
        return REFUSED

    def pass_on() -> None:
        with suppress(OSError):
            while data := os.read(0, PIECE):
                line.sendall(HEAD.pack(INPUT, len(data)) + data)
            line.sendall(HEAD.pack(INPUT_ENDS, 0))

    threading.Thread(target=pass_on, daemon=True).start()
    while head := far.read(HEAD.size):
        kind, size = HEAD.unpack(head)
        data = far.read(size)
        if kind == ENDED:
            return int(struct.unpack(">i", data)[0])
        while data:
            data = data[os.write(1 if kind == OUTPUT else 2, data):]
    return REFUSED


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        asyncio.run(serve(sys.argv[2:]))
    os._exit(on(*sys.argv[2:]))
