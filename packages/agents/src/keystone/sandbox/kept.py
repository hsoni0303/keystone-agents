"""The copies kept of what agents have in their own sandboxes: one packed file for each person's chat, as large as
`sandbox.keep_mb` allows, removed with the chat. The server never looks into one: code in the sandbox packed it, and it
is only ever unpacked in a sandbox (`image/keep.py`)."""

from __future__ import annotations

import shlex
from contextlib import suppress
from importlib.resources import files
from pathlib import Path
from typing import Any

from keystone.core.folders import ChatFolders, put_whole
from keystone.sandbox.docker import HARNESS

KEEP = files("keystone.sandbox").joinpath("image/keep.py")
PACKED = f"{HARNESS}/kept.tgz"
TIME_S = 120


class KeptFiles:
    def __init__(self, root: Path, most_mb: int) -> None:
        self.folders = ChatFolders(root, "")
        self.most_bytes = most_mb * 1_000_000

    def of(self, person: str, thread: str) -> Path:
        """Where the copy of this person's chat lies."""
        return self.folders.chat(thread) / f"{person}.tgz"

    def save(self, copy: Path, box: Any, seen: str) -> tuple[str, str]:
        """Copy the sandbox's files if they are not as they were `seen` last; returns how they are now, and what the
        agent must know of it."""
        ran = box.execute(f"python -I {HARNESS}/keep.py save {self.most_bytes} {shlex.quote(seen or '-')}",
                          timeout=TIME_S)
        state, _, now = (ran.output or "").strip().partition(" ")
        if state == "same":
            return seen, ""
        if state == "large":
            return now, (f"(The files here are more than the {self.most_bytes // 1_000_000} MB that are kept: if this "
                         "sandbox ends, the next one has them as they were before this command.)\n")
        if state != "saved":
            return seen, ""
        (packed,) = box.download_files([PACKED])
        if packed.content is None or len(packed.content) > self.most_bytes:
            return seen, ""
        copy.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with put_whole(copy) as part:
            part.write_bytes(packed.content)
        return now, ""

    def load(self, copy: Path, box: Any) -> bool:
        """Get a new sandbox ready to be copied, and put the files back if there are any."""
        there = [(f"{HARNESS}/keep.py", KEEP.read_bytes())]
        with suppress(FileNotFoundError):
            there.append((PACKED, copy.read_bytes()))
        box.upload_files(there)
        if len(there) == 1:
            return False
        return (box.execute(f"python -I {HARNESS}/keep.py load", timeout=TIME_S).output or "").strip() == "loaded"

    def drop(self, thread: str) -> None:
        self.folders.drop(thread)
