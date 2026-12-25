"""Files kept for chats: a folder for each chat, with numbered folders in it. The chat's key already carries the
person's id (`keystone.core.principal.thread_key`), so nobody reaches another person's files."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from keystone.core.principal import owner_of

ABOUT = "about.json"
M = TypeVar("M", bound=BaseModel)


@contextmanager
def put_whole(path: Path) -> Iterator[Path]:
    """A file to write, that only this server's user may read; it takes the place of `path` once it is written. So
    whoever reads `path` finds a whole one, also while two servers write it."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".part")
    os.close(handle)
    part = Path(name)
    try:
        yield part
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


class ChatFolders:
    """Numbered folders (`file1`, `file2`) of every chat under `root`."""

    def __init__(self, root: Path, prefix: str) -> None:
        self.root = root
        self.prefix = prefix

    def chat(self, thread: str) -> Path:
        owner, name = owner_of(thread), hashlib.blake2b(thread.encode(), digest_size=16).hexdigest()
        return self.root / (f"{owner}-{name}" if owner else name)

    def used(self, thread: str, files: str = "*") -> int:
        """Bytes of the `files` kept in all chats of the person this chat belongs to; of this chat, when it is
        nobody's."""
        owner = owner_of(thread)
        chats = f"{owner}-*" if owner else self.chat(thread).name
        return sum(p.stat().st_size for p in self.root.glob(f"{chats}/{self.prefix}*/{files}"))

    def made(self, thread: str) -> list[Path]:
        """The chat's folders, in the order they were made."""
        return sorted((p for p in self.chat(thread).glob(f"{self.prefix}*") if p.is_dir()), key=self._number)

    def _number(self, folder: Path) -> int:
        return int(folder.name.removeprefix(self.prefix))

    def reserve(self, thread: str) -> Path:
        """A folder with the chat's next number. Numbers are not used twice, so an id in the chat's history never
        comes to mean another file."""
        chat = self.chat(thread)
        chat.mkdir(parents=True, exist_ok=True, mode=0o700)
        counter = chat / "last"
        number = int(counter.read_text()) + 1 if counter.exists() else 1
        counter.write_text(str(number))
        made = chat / f"{self.prefix}{number}"
        made.mkdir(mode=0o700)
        return made

    @contextmanager
    def filling(self, thread: str) -> Iterator[Path]:
        """A new folder to fill, `describe` last; it is taken away again when that fails."""
        made = self.reserve(thread)
        try:
            yield made
        except BaseException:
            shutil.rmtree(made, ignore_errors=True)
            raise

    @staticmethod
    def describe(folder: Path, about: BaseModel) -> None:
        """Write down what is in a folder: from now on it is listed."""
        (folder / ABOUT).write_text(about.model_dump_json(), "utf-8")

    def described(self, thread: str, about: type[M]) -> list[M]:
        """What was written down of each of the chat's folders, in the order they were made."""
        return [about.model_validate_json((p / ABOUT).read_text("utf-8")) for p in self.made(thread)
                if (p / ABOUT).exists()]

    def drop(self, thread: str) -> None:
        """Remove everything of a chat."""
        shutil.rmtree(self.chat(thread), ignore_errors=True)

    def sweep(self, days: float) -> int:
        """Remove what was made longer ago than `days`; returns how many folders went."""
        before = time.time() - days * 86_400
        old = [p for p in self.root.glob(f"*/{self.prefix}*") if p.is_dir() and p.stat().st_mtime < before]
        for folder in old:
            shutil.rmtree(folder, ignore_errors=True)
        return len(old)
