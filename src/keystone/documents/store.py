"""Files attached to a chat: the file as it came, and what was read out of it."""

from __future__ import annotations

import asyncio
import hashlib
import re
import shutil
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from keystone.core.errors import KeystoneError, NotFoundError
from keystone.core.fencing import without_hidden
from keystone.core.folders import ChatFolders
from keystone.core.results import utcnow
from keystone.documents.config import FilesConfig
from keystone.documents.model import Document, DocumentError, Table
from keystone.documents.pictures import See, look_at_pages
from keystone.documents.readers import ENDINGS
from keystone.documents.worker import read_file

READING_AT_ONCE = 2
TABLES_LISTED = 12


class AttachmentError(KeystoneError):
    code = "files.refused"


class Attachment(BaseModel):
    """One attached file, as listed to the person and to agents."""

    id: str
    name: str
    kind: str
    size: int
    pages: int | None = None
    passages: int = 0
    tables: int = 0
    lists: list[str] = Field(default_factory=list, description="each table: where it is, its rows and columns")
    notes: list[str] = Field(default_factory=list)
    sha256: str
    added_at: datetime = Field(default_factory=utcnow)

    def described(self) -> str:
        parts = [self.kind, f"{self.pages} pages" if self.pages else "", f"{self.passages} passages",
                 f"{self.tables} tables" if self.tables else "", *self.notes]
        return "\n".join([f"{self.id}: {self.name} ({', '.join(p for p in parts if p)})",
                          *(f"  - {one}" for one in self.lists)])


def _described(table: Table, number: int) -> str:
    """A table by its place and columns."""
    return f"{table.place(number)}: {table.total} rows; columns {', '.join(table.rows[0]) if table.rows else 'none'}"


def plain_name(name: str) -> str:
    """The file's name without folders, invisible characters, or marks that mean something in a prompt or a path."""
    last = re.split(r"[/\\]", without_hidden(name))[-1]
    kept = re.sub(r"\s+", " ", re.sub(r"[^\w .,()&+'-]", "_", last)).strip(" .") or "file"
    stem, dot, ending = kept.rpartition(".")
    return f"{stem[:100]}{dot}{ending[:10]}" if stem else kept[:100]


class Attachments:
    """The files of every chat, kept under `root`. Something else that holds files (`holder`: a binder) has its own,
    where its key stands for the chat's."""

    def __init__(self, config: FilesConfig | None = None, root: Path | None = None, see: See | None = None, *,
                 holder: str = "chat", prefix: str = "file") -> None:
        self.config = config or FilesConfig()
        self.holder = holder
        self.see = see
        """The model that looks at pages that are pictures; None: they are named as not read."""
        self.folders = ChatFolders((root or Path.cwd()) / self.config.dir, prefix)
        self._reading: asyncio.Semaphore | None = None

    def list(self, thread: str) -> list[Attachment]:
        """The chat's files, in the order they came."""
        return self.folders.described(thread, Attachment)

    def find(self, thread: str, wanted: str) -> Attachment:
        """One of the chat's files, by id or name."""
        files = self.list(thread)
        for a in files:
            if wanted.strip() == a.id or wanted.strip().casefold() == a.name.casefold():
                return a
        raise NotFoundError(f"no attached file '{wanted}'",
                            fix=f"attached: {', '.join(f'{a.id} ({a.name})' for a in files) or 'none'}")

    def document(self, thread: str, wanted: str) -> Document:
        """What was read out of one of the chat's files."""
        folder = self.folders.chat(thread) / self.find(thread, wanted).id
        return Document.model_validate_json((folder / "document.json").read_text("utf-8"))

    def original(self, thread: str, wanted: str) -> Path:
        """The file as it came."""
        return next((self.folders.chat(thread) / self.find(thread, wanted).id).glob("original.*"))

    async def add(self, thread: str, name: str, data: bytes) -> Attachment:
        """Keep a file and read it. Refused, and nothing kept, when it is too large, one too many, or unreadable.
        The same file sent again (a retry, a client that sends its whole history) is the one already kept."""
        limits = self.config
        name = plain_name(name)
        kind = ENDINGS.get(ending := Path(name).suffix.lower())
        if kind is None:
            raise AttachmentError(f"'{name}' is not a kind of file that can be read here",
                                  fix=f"send one of: {', '.join(sorted(ENDINGS))}")
        if len(data) > limits.max_bytes:
            raise AttachmentError(f"'{name}' is larger than {limits.max_bytes:,} bytes")
        digest = hashlib.sha256(data).hexdigest()
        if (kept := next((a for a in self.list(thread) if a.sha256 == digest), None)) is not None:
            return kept
        if len(self.folders.made(thread)) >= limits.max_files:
            raise AttachmentError(f"this {self.holder} already has {limits.max_files} files", fix="remove one first")
        if limits.keep_days is not None:
            self.folders.sweep(limits.keep_days)
        if self.folders.used(thread, "original.*") + len(data) > limits.max_total_bytes:
            raise AttachmentError(f"your files take up all of the {limits.max_total_bytes:,} bytes you may keep",
                                  fix=f"remove one, in this {self.holder} or another")
        try:
            with self.folders.filling(thread) as folder:
                original = folder / f"original{ending}"
                await asyncio.to_thread(original.write_bytes, data)
                self._reading = self._reading or asyncio.Semaphore(READING_AT_ONCE)
                async with self._reading:
                    found = await read_file(original, kind, limits.read)
                found = await look_at_pages(original, found, self.see, thread, limits.pictures, limits.read)
                about = Attachment(id=folder.name, name=self._unused(thread, name), kind=found.kind, size=len(data),
                                   pages=found.pages, passages=len(found.passages), tables=len(found.tables),
                                   lists=[_described(t, n) for n, t in enumerate(found.tables[:TABLES_LISTED], 1)],
                                   notes=found.left_out(), sha256=digest)
                (folder / "document.json").write_text(found.model_dump_json(), "utf-8")
                self.folders.describe(folder, about)
        except DocumentError as exc:
            raise AttachmentError(f"'{name}' was not attached: {exc.message}", fix=exc.fix) from exc
        return about

    def remove(self, thread: str, wanted: str) -> Attachment:
        found = self.find(thread, wanted)
        shutil.rmtree(self.folders.chat(thread) / found.id)
        return found

    def _unused(self, thread: str, name: str) -> str:
        taken = {a.name.casefold() for a in self.list(thread)}
        path, n, free = Path(name), 1, name
        while free.casefold() in taken:
            n += 1
            free = f"{path.stem} ({n}){path.suffix}"
        return free
