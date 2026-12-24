"""What people share. A share is a copy: what is said in the chat later is not in it, and what is deleted there takes
its shares along."""

from __future__ import annotations

import asyncio
import secrets
import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keystone.core.background import every
from keystone.core.errors import KeystoneError, NotFoundError, existing
from keystone.core.hashing import new_id, secret_hash
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.shares.config import SharesConfig
from keystone.storage import LastingShares, Said, Share, SharedFile, SharesHere, ShareStore
from keystone.storage.shared import StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone

SWEEP_SECONDS = 3600.0
ENDED = "this link doesn't work, or not any more"


class ShareError(KeystoneError):
    code = "share.refused"


@dataclass(frozen=True)
class Made:
    """A new share, and the only time its key is seen."""

    share: Share
    key: str


class Shares:
    def __init__(self, keystone: Keystone, config: SharesConfig | Mapping[str, Any] | None = None, *,
                 store: ShareStore | None = None) -> None:
        """`config`: the project's `shares:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(SharesConfig, "shares", keystone.project, config)
        self.root = Path(keystone.builder.root) / self.config.dir
        self.store: StoreInUse[ShareStore] = StoreInUse(keystone, store, SharesHere, LastingShares)
        keystone.services["shares"] = self
        keystone.on_forget.append(self._chat_deleted)

    def __bool__(self) -> bool:
        return self.keystone.features.shares and self.given

    async def share(self, person: Principal, thread: str, title: str, *, days: int | None = None,
                    files: Sequence[str] = ()) -> Made:
        """Share what is answered in a chat (its stored thread) until now. `files`: the ids of those of the chat's
        files that go along; none does by itself. The caller has seen that the chat is theirs and not incognito."""
        days = min(self.config.days, self.config.most_days) if days is None else days
        if not 1 <= days <= self.config.most_days:
            raise ShareError(f"a link works for 1 to {self.config.most_days} days")
        said = [Said(question=t["question"], answer=t["text"], at=t.get("at"), by_agent=bool(t.get("by_agent")))
                for t in await self.keystone.turns(thread) if t.get("text")]
        if not said:
            raise ShareError("nothing is answered in this chat yet")
        sources = self._sources(thread, files)
        key, now = secrets.token_urlsafe(32), utcnow()
        share = Share(id=new_id(), owner=person.hashed_id(), key_hash=secret_hash(key),
                      workspace=person.workspace, thread=thread, title=title, said=said, created_at=now,
                      files=[SharedFile(id=str(n), name=name, size=path.stat().st_size)
                             for n, (name, path) in enumerate(sources, 1)], expires_at=now + timedelta(days=days))
        await asyncio.to_thread(self._copy, share.id, sources)
        if not await (await self.store()).keep(share, most=self.config.most):
            await self._remove([share.id])
            raise ShareError(f"there are {self.config.most} links already", fix="end one first")
        return Made(share, key)

    def _sources(self, thread: str, ids: Sequence[str]) -> list[tuple[str, Path]]:
        """The files of these ids, with their names: attached ones, and all that belong to a made one."""
        attached, made = self.keystone.attachments, self.keystone.artifacts.store
        found: list[tuple[str, Path]] = []
        for id in dict.fromkeys(ids):
            if (one := next((a for a in attached.list(thread) if a.id == id), None)) is not None:
                found.append((one.name, attached.original(thread, id)))
            elif (artifact := next((a for a in made.list(thread) if a.id == id), None)) is not None:
                found += [(f.name, made.file(thread, id, f.name)) for f in artifact.files]
            else:
                raise NotFoundError(f"this chat has no file '{id}'")
        return found

    def _copy(self, id: str, sources: Iterable[tuple[str, Path]]) -> None:
        for n, (_, path) in enumerate(sources, 1):
            folder = self.root / id
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(path, folder / str(n))

    async def opened(self, key: str, reader: Principal | None) -> Share:
        """What a link shows. `reader`: who is signed in; needed unless the project shares with anyone."""
        found = await (await self.store()).opened(secret_hash(key)) if self else None
        if found is None or (self.config.open_to == "signed_in" and (
                reader is None or reader.workspace != found.workspace)):
            raise NotFoundError(ENDED)
        return found

    def file(self, share: Share, id: str) -> tuple[SharedFile, Path]:
        found = existing(next((f for f in share.files if f.id == id), None), f"file '{id}'")
        return found, self.root / share.id / found.id

    async def end(self, person: Principal, id: str) -> None:
        """The link shows nothing from now on, and its copy is deleted."""
        existing(await (await self.store()).delete(person.hashed_id(), id), f"shared chat '{id}'")
        await self._remove([id])

    def link(self, key: str) -> str | None:
        return self.config.link.replace("{key}", key) if self.config.link else None

    async def _chat_deleted(self, thread: str) -> None:
        await self._remove(await (await self.store()).leave_chat(thread))

    async def _remove(self, ids: Iterable[str]) -> None:
        for id in ids:
            await asyncio.to_thread(shutil.rmtree, self.root / id, ignore_errors=True)

    async def watch(self) -> None:
        """Delete the copies whose day has come, now and once an hour."""
        if self:
            await every(SWEEP_SECONDS, self._end_old, "shared chats that ended could not be deleted")

    async def _end_old(self) -> None:
        await self._remove(await (await self.store()).end_old())

