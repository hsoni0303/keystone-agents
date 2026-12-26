"""The person's folder on the computer their agents use: it lies in `files` where commands start. Before a command it
is laid in as it is, and what the command wrote there is taken out again. Nothing of the person is mounted there, so a
program changes no file behind the folder's back, and what comes out is checked like anything from outside."""

from __future__ import annotations

import asyncio
import io
import logging
import tarfile
import weakref
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from keystone.computer import Computer
from keystone.core.errors import KeystoneError
from keystone.folder.kept import FolderError, kept_as

if TYPE_CHECKING:
    from keystone.folder.book import Folder

log = logging.getLogger("keystone.folder")
FILES = "files"
MARK = ".laid"
"""Whatever changed later than this was changed by the command. The time a program can't set is looked at (ctime)."""
MOST_AT_ONCE = 4
"""Times the largest file there may be: what one command may bring."""


@dataclass
class _There:
    """What lies on a computer as we last saw it."""

    life: str
    files: dict[str, str] = field(default_factory=dict)
    """The hash of each, by path."""
    one: asyncio.Lock = field(default_factory=asyncio.Lock)


class Laying:
    def __init__(self, folder: Folder) -> None:
        self.folder = folder
        self._there: weakref.WeakKeyDictionary[Computer, _There] = weakref.WeakKeyDictionary()

    async def lay(self, owner: str, computer: Computer) -> None:
        """Have the folder there as it is now."""
        there = self._there.get(computer)
        if there is None or there.life != computer.machine.life:
            there = self._there[computer] = _There(computer.machine.life)
        async with there.one:
            await asyncio.to_thread(self._lay, owner, computer, there)

    def _lay(self, owner: str, computer: Computer, there: _There) -> None:
        known = self.folder.known(owner)
        new = [kept for path, kept in known.items() if there.files.get(path) != kept.sha256]
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as tar:
            for kept in new:
                data = self.folder.read(owner, kept.path)
                about = tarfile.TarInfo(kept.path)
                about.size, about.mtime = len(data), int(kept.at.timestamp())
                tar.addfile(about, io.BytesIO(data))
        gone = [path for path in there.files if path not in known]
        script = f'mkdir -p {FILES} && cd {FILES} && tar -x --no-same-owner && rm -f -- "$@" && touch ../{MARK}'
        code, said = computer.machine.said(computer.machine.on_it(["sh", "-c", script, "sh", *gone], given=True),
                                           given=packed.getvalue())
        if code:
            raise FolderError(f"the person's files could not be laid into the computer: {said.strip()[-200:]}")
        there.files = {path: kept.sha256 for path, kept in known.items()}

    async def fetch(self, owner: str, computer: Computer, *, by: str | None, thread: str | None = None,
                    outside: bool = False) -> tuple[list[str], list[str]]:
        """Keep what was changed there since it was laid: the files kept, and why others were not. `by`: the agent
        whose command it was; none: the person themselves."""
        there = self._there.get(computer)
        if there is None or there.life != computer.machine.life:
            return [], []
        async with there.one:
            return await asyncio.to_thread(self._fetch, owner, computer, there, by, thread, outside)

    async def handed(self, computer: Computer, to: Literal["agent", "person"]) -> None:
        """The person finds their files on the computer they take, and what they change there is their own."""
        if self.folder:
            try:
                if to == "person":
                    await self.lay(computer.owner, computer)
                else:
                    await self.fetch(computer.owner, computer, by=None)
            except KeystoneError:
                log.warning("the person's folder was not brought to their computer or back", exc_info=True)

    def _fetch(self, owner: str, computer: Computer, there: _There, by: str | None, thread: str | None, outside: bool
               ) -> tuple[list[str], list[str]]:
        most = MOST_AT_ONCE * self.folder.config.max_bytes
        script = f"cd {FILES} && find . -type f -cnewer ../{MARK} -print0 | tar -c --null --no-recursion -T -"
        code, packed = computer.machine.raw(computer.machine.on_it(["sh", "-c", script]), most=most)
        if len(packed) > most:
            return [], [f"more than {most:,} bytes were written at once"]
        if code or not packed:
            return [], []
        outside = outside or any(kept.from_outside for kept in self.folder.known(owner).values())
        kept, not_kept = list[str](), list[str]()
        try:
            for path, data in _files(packed, self.folder.config.max_bytes):
                try:
                    file = kept_as(path, data, by=by, how="program" if by else "person", thread=thread,
                                   from_code=by is not None, from_outside=outside or by is None)
                    if there.files.get(file.path) == file.sha256:
                        continue
                    self.folder.write(owner, file, data)
                    there.files[file.path] = file.sha256
                    kept.append(file.path)
                except KeystoneError as exc:
                    there.files.pop(path.removeprefix("./"), None)  # the folder's own is laid there again
                    not_kept.append(exc.advice)
        except tarfile.TarError:
            log.warning("what a computer handed back could not be read", exc_info=True)
        return kept, not_kept


def _files(packed: bytes, most: int) -> list[tuple[str, bytes]]:
    """Plain files only, read in memory: the computer is not trusted, and a link could lead anywhere."""
    found = []
    with tarfile.open(fileobj=io.BytesIO(packed), mode="r:") as tar:
        for one in tar:
            if one.isreg() and not one.issparse() and one.size <= most and (body := tar.extractfile(one)) is not None:
                found.append((one.name, body.read()))
    return found
