"""A sandbox that stays for a chat: the place where an agent with `filesystem: sandbox` keeps files and runs commands.
Each chat has one, started at its first use and shared by the whole team. It ends by itself after its profile's
`timeout_s`, or fails; the next one has the files as they were after the last command, and the agent is told."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Any, TypeVar

from deepagents.backends.protocol import ExecuteResponse
from deepagents.backends.sandbox import BaseSandbox
from langgraph.runtime import get_runtime

from keystone.core.errors import described
from keystone.core.run import current
from keystone.core.shell import SandboxError
from keystone.sandbox.life import Cause, answers, cause_of, ended

if TYPE_CHECKING:
    from pathlib import Path

    from keystone.sandbox.kept import KeptFiles

T = TypeVar("T")
FAILED: dict[Cause, str] = {"stopped": "stopped working", "memory": "had used all of its memory and was ended"}
BACK = "Its files are as they were after the last command that ended; nothing that ran is running any more."
NOT_BACK = "The files of the old one are gone."
MARGIN_S = 5


class _Box:
    """One chat's sandbox: the running one, and the next in its place when that one ends."""

    def __init__(self, sandboxes: ChatSandbox, copy: Path | None, tell: Callable[..., object]) -> None:
        self.lock = threading.Lock()
        self.sandboxes, self.copy, self.tell = sandboxes, copy, tell
        self.box: Any = None
        self.working = 0
        """How much is done with it now."""
        self.ends = 0.0
        self.seen = ""
        self.note = ""
        """What the agent is told with its next command."""

    def use(self, work: Callable[[Any], T], failed: Callable[[T], bool], *, command: bool, changes: bool = True) -> T:
        """Do something with the sandbox. When it turns out to be gone the next one is made ready, where work with
        files is done once more. A `command` is not: it may be what ended it, and whether it ran is not known.
        `changes`: it may have changed files."""
        with self.lock:
            box = self._running()
        done = _tried(work, box)
        if (isinstance(done, Exception) or failed(done)) and not answers(box):
            with self.lock:
                if self.box is box:  # else another member of the team has found out first
                    self._replace(box, command)
                box = self.box
            if not command:
                done = _tried(work, box)
        if changes and self.copy is not None:
            with self.lock:
                if self.box is box:
                    self._keep(box)
        if isinstance(done, Exception):
            raise done
        return done

    def _keep(self, box: Any) -> None:
        kept, copy = self.sandboxes.kept, self.copy
        saved = _tried(lambda box: kept.save(copy, box, self.seen), box) if kept and copy else None
        if isinstance(saved, tuple):
            self.seen, self.note = saved[0], self.note + saved[1]

    def _replace(self, box: Any, command: bool) -> None:
        began = time.monotonic()
        cause, self.box = cause_of(box), None
        self.sandboxes.failed(box, cause)
        self._start(FAILED[cause], "The command was not run again. " if command else "")
        self.tell("sandbox.moved", why=cause, repeated=0, lost=0, changed=0,
                  seconds=round(time.monotonic() - began, 2))

    def _running(self) -> Any:
        if self.box is not None and time.monotonic() < self.ends:
            return self.box
        return self._start("had run out its time" if self.box is not None else "")

    def _start(self, why: str, more: str = "") -> Any:
        """A new sandbox with the files as they were last. `why`: what became of the one before, if there was one."""
        self._end()
        self.box = self.sandboxes.start()
        self.ends, self.seen = time.monotonic() + self.sandboxes.seconds - MARGIN_S, ""
        kept = self.sandboxes.kept
        back = kept is not None and self.copy is not None and kept.load(self.copy, self.box)
        if why or back:
            self.note = (f"(The sandbox {why or 'of before is gone'}: this is a new one. "
                         f"{more}{BACK if back else NOT_BACK})\n")
        return self.box

    def _end(self) -> None:
        if self.box is not None:
            self.sandboxes.end(self.box)
        self.box = None

    def close(self) -> None:
        with self.lock:
            self._end()


def _tried(work: Callable[[Any], T], box: Any) -> T | Exception:
    try:
        return work(box)
    except Exception as exc:  # each provider has errors of its own for a sandbox that is gone
        return exc


def _file_work(name: str, *, changes: bool = False) -> tuple[Any, Any]:
    """A file tool of Deep Agents, done by the sandbox itself, for both ways it is called."""
    def work(self: ChatSandbox, *given: Any, **named: Any) -> Any:
        with self.of_chat() as held:
            return held.use(lambda box: getattr(box, name)(*given, **named), _file_failed,
                            command=False, changes=changes)

    async def awork(self: ChatSandbox, *given: Any, **named: Any) -> Any:
        return await asyncio.to_thread(work, self, *given, **named)

    return work, awork


def _file_failed(done: Any) -> bool:
    """Whether work with files may have failed: a list of nothing is also what a sandbox that is gone gives."""
    return any(getattr(one, "error", None) or not getattr(one, "entries", True) or not getattr(one, "matches", True)
               for one in (done if isinstance(done, list) else [done]))


class ChatSandbox(BaseSandbox):
    """The running chat's own sandbox. At most `most` are open: the one unused longest is ended for a new one,
    but none while it works. With `kept`, the next sandbox of a chat has the files of the one before."""

    def __init__(self, start: Callable[[], Any], *, seconds: float, most: int, end: Callable[[Any], None] = ended,
                 failed: Callable[[Any, Cause], None] = lambda box, cause: ended(box), kept: KeptFiles | None = None
                 ) -> None:
        self.start, self.end, self.failed, self.seconds, self.kept = start, end, failed, seconds, kept
        self._most = most
        self._boxes: OrderedDict[tuple[str, str], _Box] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def id(self) -> str:
        return "chat-sandbox"

    @contextmanager
    def of_chat(self) -> Iterator[_Box]:
        ctx = current(get_runtime())
        person = ctx.principal.hashed_id()
        key = (person, ctx.thread_id or ctx.run_id)
        copy = self.kept.of(person, ctx.thread_id) if self.kept is not None and ctx.thread_id else None
        with self._lock:
            idle = [k for k, box in self._boxes.items() if not box.working and k != key]
            over = len(self._boxes) + (key not in self._boxes) - self._most
            if over > len(idle) and key not in self._boxes:
                raise SandboxError("every sandbox of this server is at work", fix="try again in a minute")
            held = self._boxes.setdefault(key, _Box(self, copy, ctx.emit))
            held.tell = ctx.emit
            held.working += 1
            self._boxes.move_to_end(key)
            closing = [self._boxes.pop(k) for k in idle[:max(0, over)]]
        try:
            for box in closing:
                box.close()
            yield held
        finally:
            with self._lock:
                held.working -= 1

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        with self.of_chat() as held:
            try:
                done: ExecuteResponse = held.use(lambda box: box.execute(command, timeout=timeout),
                                                 lambda ran: ran.exit_code != 0, command=True)
            except Exception as exc:
                if not held.note:
                    raise
                done = ExecuteResponse(output=described(exc), exit_code=1)
            note, held.note = held.note, ""
        return replace(done, output=note + done.output) if note else done

    ls, als = _file_work("ls")
    read, aread = _file_work("read")
    write, awrite = _file_work("write", changes=True)
    edit, aedit = _file_work("edit", changes=True)
    delete, adelete = _file_work("delete", changes=True)
    glob, aglob = _file_work("glob")
    grep, agrep = _file_work("grep")
    upload_files, aupload_files = _file_work("upload_files", changes=True)
    download_files, adownload_files = _file_work("download_files")

    def forget(self, thread: str) -> None:
        """End those of a chat that is deleted, and remove what was kept of them."""
        with self._lock:
            boxes = [self._boxes.pop(key) for key in list(self._boxes) if key[1] == thread]
        for box in boxes:
            box.close()
        if self.kept is not None:
            self.kept.drop(thread)

    def close(self) -> None:
        """End them all."""
        with self._lock:
            boxes = list(self._boxes.values())
            self._boxes.clear()
        for box in boxes:
            box.close()
