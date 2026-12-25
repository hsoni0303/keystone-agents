"""The index of a collection: one SQLite file with every document's entries, their vectors and its tables. A document
is replaced as a whole, so a search sees it as it was or as it is."""

from __future__ import annotations

import json
import sqlite3
from array import array
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path

from keystone.context.ranking import BM25, unit, words
from keystone.core.results import utcnow
from keystone.documents import Table
from keystone.rag.entries import Entry

FORMAT = "2"
"""Raised when files are read differently: what was indexed before is then read again."""
SCHEMA = """
CREATE TABLE IF NOT EXISTS about (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (name TEXT PRIMARY KEY, sha256 TEXT NOT NULL, read_at TEXT NOT NULL, pages INTEGER,
    notes TEXT NOT NULL, tables TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries (document TEXT NOT NULL, place INTEGER NOT NULL, entry TEXT NOT NULL, vector BLOB,
    PRIMARY KEY (document, place));
"""


@dataclass(frozen=True)
class Indexed:
    """One document as the index knows it."""

    name: str
    sha256: str
    read_at: datetime
    pages: int | None = None
    notes: list[str] = field(default_factory=list)
    pictures: list[int] = field(default_factory=list)
    """Pages with a picture nobody read."""


@dataclass
class Snapshot:
    """The entries at one moment, in memory, ready to be searched."""

    version: int
    documents: dict[str, Indexed]
    of: list[str]
    """The document of each entry."""
    entries: list[Entry]
    vectors: list[array[float]] | None
    """One of length one for each entry; None when any is missing."""

    @cached_property
    def by_words(self) -> BM25:
        return BM25([words(e.searched) for e in self.entries])


class Index:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._last: Snapshot | None = None

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            connection.executescript(SCHEMA)
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _about(db: sqlite3.Connection, key: str) -> str | None:
        found = db.execute("SELECT value FROM about WHERE key = ?", (key,)).fetchone()
        return str(found[0]) if found else None

    @staticmethod
    def _set(db: sqlite3.Connection, key: str, value: str) -> None:
        db.execute("INSERT OR REPLACE INTO about VALUES (?, ?)", (key, value))

    def _changed(self, db: sqlite3.Connection) -> None:
        self._set(db, "version", str(int(self._about(db, "version") or 0) + 1))

    def fits(self, embeddings: str) -> bool:
        """Whether what is indexed was read by this version and its vectors made with these embeddings."""
        with self._open() as db:
            return (self._about(db, "format"), self._about(db, "embeddings")) == (FORMAT, embeddings)

    def start(self, embeddings: str) -> None:
        """Empty, for these embeddings."""
        with self._open() as db:
            db.execute("DELETE FROM documents")
            db.execute("DELETE FROM entries")
            self._set(db, "format", FORMAT)
            self._set(db, "embeddings", embeddings)
            self._changed(db)

    def documents(self) -> dict[str, Indexed]:
        if not self.path.exists():
            return {}
        with self._open() as db:
            return self._documents(db)

    @staticmethod
    def _documents(db: sqlite3.Connection) -> dict[str, Indexed]:
        rows = db.execute("SELECT name, sha256, read_at, pages, notes FROM documents ORDER BY name")
        found = {}
        for name, sha, at, pages, notes in rows:
            said = json.loads(notes)
            known = said if isinstance(said, dict) else {"notes": said}  # a list: indexed in format 1
            found[name] = Indexed(name, sha, datetime.fromisoformat(at), pages, **known)
        return found

    def put(self, name: str, sha256: str, entries: Sequence[Entry], vectors: Sequence[Sequence[float]] | None,
            tables: Sequence[Table], *, pages: int | None = None, notes: Sequence[str] = (),
            pictures: Sequence[int] = ()) -> None:
        """A document in place of what was indexed under its name."""
        kept = [array("f", unit(v)).tobytes() for v in vectors] if vectors is not None else [None] * len(entries)
        with self._open() as db:
            db.execute("DELETE FROM entries WHERE document = ?", (name,))
            db.execute("INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?, ?)",
                       (name, sha256, utcnow().isoformat(), pages,
                        json.dumps({"notes": list(notes), "pictures": list(pictures)}),
                        json.dumps([t.model_dump(mode="json") for t in tables])))
            db.executemany("INSERT INTO entries VALUES (?, ?, ?, ?)",
                           [(name, i, e.model_dump_json(exclude_none=True), v)
                            for i, (e, v) in enumerate(zip(entries, kept, strict=True))])
            self._changed(db)

    def remove(self, name: str) -> None:
        with self._open() as db:
            db.execute("DELETE FROM entries WHERE document = ?", (name,))
            db.execute("DELETE FROM documents WHERE name = ?", (name,))
            self._changed(db)

    def tables(self, wanted: Mapping[str, set[int]]) -> dict[tuple[str, int], Table]:
        """Tables by their document and number."""
        found: dict[tuple[str, int], Table] = {}
        with self._open() as db:
            for name, numbers in wanted.items():
                row = db.execute("SELECT tables FROM documents WHERE name = ?", (name,)).fetchone()
                held = json.loads(row[0]) if row else []
                found |= {(name, n): Table.model_validate(held[n]) for n in numbers if n < len(held)}
        return found

    def snapshot(self) -> Snapshot:
        """What can be searched now. Read again only when the index has changed, by whatever process."""
        with self._open() as db:
            version = int(self._about(db, "version") or 0)
            if self._last is not None and self._last.version == version:
                return self._last
            rows = db.execute("SELECT document, entry, vector FROM entries ORDER BY document, place").fetchall()
            documents = self._documents(db)
        vectors = [array("f", v) for _, _, v in rows if v is not None]
        self._last = Snapshot(version, documents, [name for name, _, _ in rows],
                              [Entry.model_validate_json(e) for _, e, _ in rows],
                              vectors if rows and len(vectors) == len(rows) else None)
        return self._last
