"""The folders of a Keystone's people. A file has one writer: another agent is told to write one of its own, and only
the person may replace or delete any. A text that the person shares, agents write on too. Beside the files, where no
program reaches, stands what is known of each, and the held result it was made from: read back, its figures still have
their source, units and time."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter

from keystone.core.check import named_by
from keystone.core.errors import NotFoundError
from keystone.core.folders import put_whole
from keystone.core.principal import ANONYMOUS, Principal
from keystone.core.project import settings_of
from keystone.core.results import Result
from keystone.folder.config import FolderConfig
from keystone.folder.kept import FolderError, Kept, kept_as
from keystone.folder.laying import Laying
from keystone.folder.tools import folder_tools
from keystone.tools import FOLDER_TOOLS

if TYPE_CHECKING:
    from keystone.agents import Keystone

_ALL = TypeAdapter(dict[str, Kept])


def _on_disk(path: str) -> str:
    """The same for names that a disk may take for one: `Loans.csv` and `loans.csv` on a Mac."""
    return unicodedata.normalize("NFC", path).casefold()


class Folder:
    def __init__(self, keystone: Keystone, config: FolderConfig | Mapping[str, Any] | None = None) -> None:
        """`config`: the project's `folder:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(FolderConfig, "folder", keystone.project, config)
        self.root = keystone.builder.root / self.config.dir
        self.laying = Laying(self)
        keystone.services["folder"] = self
        keystone.computers.on_hand.append(self.laying.handed)
        keystone.computers.shared = bool(self)
        for tool in folder_tools(self):
            keystone.builder.defined_tools.setdefault(tool.name, tool)
        keystone.builder.forget()

    def __bool__(self) -> bool:
        """Whether the project uses it: it has the section, or an agent has one of the tools."""
        return self.keystone.features.folder and (self.given or named_by(FOLDER_TOOLS, self.keystone.agents))

    @staticmethod
    def owner(person: Principal) -> str:
        if person.user_id == ANONYMOUS.user_id:
            raise FolderError("a folder is somebody's own, and nobody is signed in")
        return person.hashed_id()

    async def list(self, person: Principal) -> list[Kept]:
        """The person's files, by their names."""
        return sorted((await asyncio.to_thread(self.known, self.owner(person))).values(), key=lambda k: k.path)

    async def get(self, person: Principal, path: str) -> Kept:
        return self._one(await asyncio.to_thread(self.known, self.owner(person)), path)

    def file(self, person: Principal, path: str) -> Path:
        """Where the bytes of a file of theirs are."""
        owner = self.owner(person)
        return self._place(owner, self._one(self.known(owner), path).path)

    async def put(self, person: Principal, path: str, data: bytes, *, shared: bool = False,
                  thread: str | None = None) -> Kept:
        """A file the person brings. It takes the place of one of that name, whoever wrote that. `shared`: their
        agents may write on it too; `thread`: the chat it belongs to."""
        kept = kept_as(path, data, how="person", from_outside=True, shared=shared, thread=thread)
        return await asyncio.to_thread(self.write, self.owner(person), kept, data)

    async def delete(self, person: Principal, path: str) -> None:
        def gone() -> None:
            owner = self.owner(person)
            with self._changing(owner) as known:
                kept = known.pop(self._one(known, path).path)
                self._place(owner, kept.path).unlink(missing_ok=True)
                self._held(owner, kept.path).unlink(missing_ok=True)

        await asyncio.to_thread(gone)

    def known(self, owner: str) -> dict[str, Kept]:
        """What is known of an owner's files, by path."""
        about = self.root / owner / "about.json"
        return _ALL.validate_json(about.read_bytes()) if about.exists() else {}

    def result(self, owner: str, path: str) -> Result | None:
        """The held result that a file was made from."""
        held = self._held(owner, path)
        return Result.model_validate_json(held.read_bytes()) if held.exists() else None

    def read(self, owner: str, path: str) -> bytes:
        return self._place(owner, path).read_bytes()

    def write(self, owner: str, kept: Kept, data: bytes, held: Result | None = None, *, read: str | None = None
              ) -> Kept:
        """Keep a file with what is known of it, and the result it was made from. Refused when somebody else wrote the
        one that is there, or when it is too much. A shared one takes an agent's text only when the agent knows it as
        it is: it wrote it last in this chat, or `read`, the sha256 of what it opened, is that of the file."""
        limits = self.config
        if len(data) > limits.max_bytes:
            raise FolderError(f"{kept.path} is larger than {limits.max_bytes:,} bytes")
        with self._changing(owner) as known:
            there = known.get(kept.path)
            if there is not None and kept.by is not None and there.shared:
                if there.sha256 != read and not there.last_by(kept.by, kept.thread):
                    raise FolderError(f"{kept.path} is shared with the person, and you haven't read it as it is now",
                                      fix=f"open_file('{kept.path}') first, and keep what they wrote")
                kept = kept.model_copy(update={"shared": True, "thread": there.thread or kept.thread,
                                               "from_outside": kept.from_outside or there.from_outside})
            elif there is not None and kept.by is not None and there.by != kept.by:
                raise FolderError(f"{kept.path} was written by {there.by or 'the person'}, and a file has one writer",
                                  fix="write a file of your own, under another name")
            others = [k for path, k in known.items() if path != kept.path]
            if len(others) >= limits.max_files:
                raise FolderError(f"there are {limits.max_files} files already", fix="the person can delete some")
            if sum(k.size for k in others) + len(data) > limits.max_total_bytes:
                raise FolderError(f"the files take up all of the {limits.max_total_bytes:,} bytes there are",
                                  fix="the person can delete some")
            if same := next((k.path for k in others if _on_disk(k.path) == _on_disk(kept.path)), None):
                raise FolderError(f"there is '{same}' already, and some disks take the two for one file",
                                  fix="use that name, or a really different one")
            if any(k.path.startswith(f"{kept.path}/") or kept.path.startswith(f"{k.path}/") for k in others):
                raise FolderError(f"{kept.path} would be a file and a folder at once", fix="choose another name")
            for place, content in ((self._held(owner, kept.path), held.model_dump_json().encode() if held else None),
                                   (self._place(owner, kept.path), data)):
                place.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if content is None:
                    place.unlink(missing_ok=True)
                    continue
                with put_whole(place) as path:
                    path.write_bytes(content)
            known[kept.path] = kept
        return kept

    @staticmethod
    def _one(known: Mapping[str, Kept], path: str) -> Kept:
        found = known.get(path.strip().removeprefix("./").removeprefix("files/"))
        if found is None:
            raise NotFoundError(f"there is no file '{path}' in the folder",
                                fix=f"there are: {', '.join(sorted(known)[:30]) or 'none'}")
        return found

    def _place(self, owner: str, path: str) -> Path:
        return self.root / owner / "files" / path

    def _held(self, owner: str, path: str) -> Path:
        return self.root / owner / "held" / f"{hashlib.sha256(path.encode()).hexdigest()[:32]}.json"

    @contextmanager
    def _changing(self, owner: str) -> Iterator[dict[str, Kept]]:
        """What is known, to change it: one at a time, also with several servers on the same disk."""
        folder = self.root / owner
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (folder / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            known = self.known(owner)
            yield known
            with put_whole(folder / "about.json") as path:
                path.write_bytes(_ALL.dump_json(known))
