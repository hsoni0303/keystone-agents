"""A collection of documents: kept up to date from its folders, and searched by those who may."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.retrievers import BaseRetriever

from keystone.core.errors import KeystoneError
from keystone.core.fencing import without_hidden
from keystone.core.plugins import build_impl
from keystone.core.principal import ANONYMOUS, Principal
from keystone.documents import ENDINGS, Document, DocumentError, Passage, ReadLimits, Table, read_file
from keystone.documents.config import PictureConfig
from keystone.documents.pictures import See, look_at_pages
from keystone.models import ModelProvider
from keystone.models.embedding import embeddings_for
from keystone.rag.config import CollectionConfig
from keystone.rag.entries import Entry, entries_of
from keystone.rag.index import Index, Indexed, Snapshot
from keystone.rag.searching import Orderer, best, orderer

log = logging.getLogger("keystone.rag")

FIRST = 30
"""Entries looked at when there is no second look: several may be of one table."""
READING = 4
"""Files read at once while a collection is updated."""
AROUND = 3
"""Passages given before and after the one that is read around."""

NAMED = 20
"""Documents named when a name fits none of them, or several."""


def index_path(root: Path, name: str, config: CollectionConfig) -> Path:
    return root / config.dir / f"{name}.sqlite"


class KnowledgeError(KeystoneError):
    code = "knowledge.refused"


@dataclass(frozen=True)
class Hit:
    """One passage found, or one table."""

    document: str
    text: str
    page: int | None = None
    heading: str | None = None
    table: Table | None = None
    helps: bool | None = None
    """Whether the second look named it. None: there was no second look."""
    picture: bool = False
    """Whether there is a picture on its page that nobody read."""

    @property
    def passage(self) -> dict[str, Any]:
        """The passage as it is held."""
        said = {"text": self.text, "file": self.document, "page": self.page, "heading": self.heading}
        return {name: value for name, value in said.items() if value is not None}


@dataclass
class Found:
    hits: list[Hit]
    searched: int
    """Documents that were searched; 0 when a retriever does not say."""
    read_at: datetime | None = None
    """When the oldest document among the hits was read."""
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Beside:
    """A place in a document: that of a passage, or just a page."""

    text: str | None = None
    page: int | None = None


@dataclass
class Part:
    """A document, or the part of it that was asked for."""

    of: Indexed
    passages: list[Passage]
    tables: list[Table]


@dataclass
class Updated:
    """What an update did, by the names of the documents."""

    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    """Why a file could not be read. What was indexed of it before stays."""


class Collection:
    def __init__(self, name: str, config: CollectionConfig, models: ModelProvider, root: Path, *,
                 limits: ReadLimits | None = None, see: See | None = None, pictures: PictureConfig | None = None
                 ) -> None:
        self.name, self.config, self.root = name, config, root
        self.limits, self.see, self.pictures = limits or ReadLimits(), see, pictures or PictureConfig()
        self.index = Index(index_path(root, name, config))
        self.embeddings: Embeddings | None = embeddings_for(config.embeddings, models) if config.embeddings else None
        self.order: Orderer | None = orderer(config.order, models) if config.order else None
        self.retriever: Any = build_impl(config.retriever) if config.retriever else None

    def open_to(self, principal: Principal) -> bool:
        return not self.config.roles or bool(set(self.config.roles) & principal.roles)

    # keeping it up to date

    def _files(self) -> dict[str, Path]:
        """The files of its sources by the name they are cited by: their path in the folder they came with."""
        found: dict[str, Path] = {}
        for source in self.config.sources:
            place = (self.root / source).resolve()
            if not place.exists():
                raise KnowledgeError(f"knowledge.{self.name}: there is no '{source}'")
            inside = [place] if place.is_file() else sorted(p for p in place.rglob("*") if p.is_file())
            for path in inside:
                name = path.name if place.is_file() else path.relative_to(place).as_posix()
                hidden = any(part.startswith((".", "~$")) for part in Path(name).parts)
                if path.suffix.lower() in ENDINGS and not hidden:
                    found[name if name not in found else f"{place.name}/{name}"] = path
        return found

    def _made_with(self) -> str:
        """What makes its vectors, as the index remembers it."""
        named = self.config.embeddings
        if named is None or isinstance(named, str):
            return named or ""
        return named.model_dump_json()

    async def update(self, *, again: bool = False, said: Callable[[str], None] = lambda _: None) -> Updated:
        """Read what is new or changed in its sources, and drop what is gone. `again`: read everything anew."""
        if self.retriever is not None:
            raise KnowledgeError(f"knowledge.{self.name} is searched by its own retriever: nothing to update")
        files = await asyncio.to_thread(self._files)
        if again or not self.index.fits(self._made_with()):
            self.index.start(self._made_with())
        known, done, gate = self.index.documents(), Updated(), asyncio.Semaphore(READING)

        async def one(name: str, path: Path) -> None:
            async with gate:
                sha = hashlib.sha256(await asyncio.to_thread(path.read_bytes)).hexdigest()
                if name in known and known[name].sha256 == sha:
                    done.unchanged.append(name)
                    return
                said(name)
                try:
                    await self._read(name, path, sha)
                except DocumentError as exc:
                    done.failed[name] = exc.message
                    return
                (done.changed if name in known else done.added).append(name)

        await asyncio.gather(*(one(name, path) for name, path in files.items()))
        for name in known.keys() - files.keys():
            self.index.remove(name)
            done.removed.append(name)
        return done

    async def _read(self, name: str, path: Path, sha: str) -> None:
        document = await read_file(path, ENDINGS[path.suffix.lower()], self.limits)
        document = await look_at_pages(path, document, self.see, f"knowledge.{self.name}", self.pictures, self.limits)
        await self.put(name, document, sha)

    async def put(self, name: str, document: Document, sha256: str = "") -> None:
        """Index a document you read yourself, under this name."""
        entries = entries_of(name, document)
        vectors = await self.embeddings.aembed_documents([e.searched for e in entries]) \
            if self.embeddings is not None and entries else None
        await asyncio.to_thread(self.index.put, name, sha256, entries, vectors, document.tables, pages=document.pages,
                                notes=document.notes, pictures=document.pictures)

    # searching it

    async def search(self, question: str, principal: Principal = ANONYMOUS, *, show: int | None = None,
                     within: str | None = None) -> Found:
        """The passages and tables that answer the question best. `within`: only of documents with this in their
        name. Refused when the person may not read the collection: asked on every search (G15)."""
        self._ask_for(principal)
        show = show or self.config.show
        if self.retriever is not None:
            return await self._retrieved(question, show)
        snapshot = await self._snapshot()
        among = _within(snapshot, within) if within else None
        vector, notes = await self._vector(question, snapshot)
        order = await asyncio.to_thread(best, snapshot, question, vector, meaning=self.config.meaning, among=among)
        order, named = await self._ordered(question, snapshot, order, notes)
        return await self._found(snapshot, order[:show], named, notes)

    async def read(self, document: str, principal: Principal = ANONYMOUS, *, pages: range | None = None,
                   beside: Beside | None = None) -> Part:
        """A document by its name: all of it, some of its pages, or what stands around a place in it. Refused when the
        person may not read the collection: asked on every reading (G15)."""
        self._ask_for(principal)
        if not self.config.can_open:
            raise KnowledgeError(f"the documents of '{self.name}' can't be opened, only searched")
        snapshot = await self._snapshot()
        name = _named(snapshot, document)
        here = [entry for of, entry in zip(snapshot.of, snapshot.entries, strict=True) if of == name]
        texts = [entry for entry in here if entry.table is None]
        if beside is not None:
            texts = _around(name, texts, beside)
            on = {entry.page for entry in texts} - {None}
        elif pages is not None:
            texts, on = [entry for entry in texts if entry.page in pages], set(pages)
        else:
            on = set()
        numbers = {entry.table for entry in here if entry.table is not None and (not on or entry.page in on)}
        about = snapshot.documents[name]
        if not texts and not numbers:
            raise KnowledgeError(f"nothing was read from those pages of {name}",
                                 fix=f"it has {about.pages or 'no numbered'} pages")
        found = await asyncio.to_thread(self.index.tables, {name: numbers}) if numbers else {}
        return Part(about, [Passage(text=e.shown, page=e.page, heading=e.heading) for e in texts],
                    [found[place] for place in sorted(found)])

    def _ask_for(self, principal: Principal) -> None:
        if not self.open_to(principal):
            raise KnowledgeError(f"'{self.name}' is not open to this person")

    async def _snapshot(self) -> Snapshot:
        snapshot = await asyncio.to_thread(self.index.snapshot)
        if not snapshot.entries:
            raise KnowledgeError(f"nothing is indexed in '{self.name}' yet",
                                 fix=f"run: keystone knowledge update {self.name}")
        return snapshot

    async def _vector(self, question: str, snapshot: Snapshot) -> tuple[Sequence[float] | None, list[str]]:
        if self.embeddings is None or snapshot.vectors is None:
            return None, []
        try:
            return await self.embeddings.aembed_query(question), []
        except Exception:  # whatever library gives them; words still find something
            log.warning("knowledge.%s: no embedding for the question", self.name, exc_info=True)
            return None, ["searched by words alone: the server for search by meaning did not answer"]

    async def _ordered(self, question: str, snapshot: Snapshot, order: list[int], notes: list[str]
                       ) -> tuple[list[int], set[int] | None]:
        """The second look: what it names comes first, the nearest others after it, as it passes over right ones too
        (one in seven of scientific abstracts, when measured). Also what it named."""
        first = _one_of_each(snapshot, order[:FIRST] if self.config.order is None else order)
        if self.order is None or self.config.order is None or not first:
            return first, None
        first = first[:self.config.order.of]
        try:
            named = [first[p] for p in await self.order(question, [snapshot.entries[i].searched for i in first])]
        except Exception:
            log.warning("knowledge.%s: what was found was not put in order", self.name, exc_info=True)
            notes.append("not put in order by a model: it did not answer")
            return first, None
        return list(dict.fromkeys([*named, *first])), set(named)

    async def _found(self, snapshot: Snapshot, chosen: list[int], named: set[int] | None, notes: list[str]) -> Found:
        wanted: dict[str, set[int]] = {}
        for i in chosen:
            if (table := snapshot.entries[i].table) is not None:
                wanted.setdefault(snapshot.of[i], set()).add(table)
        tables = await asyncio.to_thread(self.index.tables, wanted) if wanted else {}
        hits = [_hit(snapshot.documents[snapshot.of[i]], snapshot.entries[i], tables,
                     None if named is None else i in named) for i in chosen]
        from_these = [snapshot.documents[name] for name in dict.fromkeys(h.document for h in hits)]
        notes += [f"{d.name}: {note}" for d in from_these for note in d.notes]
        return Found(hits, len(snapshot.documents), min((d.read_at for d in from_these), default=None), notes)

    async def _retrieved(self, question: str, show: int) -> Found:
        found = await self.retriever.ainvoke(question)
        hits = []
        for one in found[:show]:
            about = one.metadata
            page = about.get("page")
            hits.append(Hit(str(about.get("title") or about.get("source") or self.name), one.page_content,
                            page if isinstance(page, int) else None, about.get("heading")))
        return Found(hits, 0)

    def as_retriever(self, principal: Principal = ANONYMOUS, show: int | None = None) -> BaseRetriever:
        """This collection as a LangChain retriever, for a chain or a graph of your own."""
        from keystone.rag.retriever import CollectionRetriever

        return CollectionRetriever(collection=self, principal=principal, show=show)


def _with_name(snapshot: Snapshot, name: str) -> list[str]:
    """The documents with this in their name."""
    wanted = name.strip().casefold()
    names = [d for d in snapshot.documents if wanted in d.casefold()]
    if not names:
        some = ", ".join(sorted(snapshot.documents)[:NAMED])
        raise KnowledgeError(f"no document has '{name}' in its name", fix=f"there are: {some}")
    return names


def _within(snapshot: Snapshot, name: str) -> list[int]:
    names = set(_with_name(snapshot, name))
    return [i for i, document in enumerate(snapshot.of) if document in names]


def _named(snapshot: Snapshot, name: str) -> str:
    """The one document that is meant."""
    names = _with_name(snapshot, name)
    exact = [d for d in names if d.casefold() == name.strip().casefold()]
    if len(exact or names) > 1:
        raise KnowledgeError(f"several documents have '{name}' in their name",
                             fix=f"name one: {', '.join(names[:NAMED])}")
    return (exact or names)[0]


def _around(name: str, texts: Sequence[Entry], place: Beside) -> list[Entry]:
    """The passages at a place and those next to it."""
    at = [i for i, entry in enumerate(texts) if without_hidden(entry.shown) == place.text] or \
        [i for i, entry in enumerate(texts) if place.page is not None and entry.page == place.page]
    if not at:
        raise KnowledgeError(f"that place is not in {name} as it is now", fix="search again, or read it by its name")
    return list(texts[max(0, at[0] - AROUND):at[-1] + AROUND + 1])


def _one_of_each(snapshot: Snapshot, order: Sequence[int]) -> list[int]:
    """The best entry of each table; every passage."""
    seen: set[tuple[str, int]] = set()
    kept = []
    for i in order:
        table = snapshot.entries[i].table
        if table is not None:
            if (snapshot.of[i], table) in seen:
                continue
            seen.add((snapshot.of[i], table))
        kept.append(i)
    return kept


def _hit(of: Indexed, entry: Entry, tables: dict[tuple[str, int], Table], helps: bool | None) -> Hit:
    table = tables.get((of.name, entry.table)) if entry.table is not None else None
    return Hit(of.name, entry.shown, entry.page, entry.heading, table, helps, entry.page in of.pictures)
