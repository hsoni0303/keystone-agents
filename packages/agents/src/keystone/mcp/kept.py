"""Reads kept on disk between questions (`mcp.<name>.keep`). Data that is loaded once a night gives every question the
same rows until the next load, so a read is made once per load and handed to every later question that may see it.

- What says that the data is still the same is a **stamp**: what a tool of the server answers (`changes_with`), asked
  once per question. A new load is a new stamp, so an older load's read is never handed out. The day counts too, since
  a server may work with "today".
- Who may have it: only the same person, unless `shared` says that everyone with the same access sees the same rows.
- What is kept: whole answers without an error, of tools that only read, from a server you trust.
- One reader at a time: a question that needs what another is reading waits for that read, in this process or another.
- The store is a copy, never the source: when it can't be used, the server is read as without it."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from keystone.core.folders import put_whole
from keystone.core.hashing import fingerprint
from keystone.core.principal import Principal
from keystone.mcp.config import KeepConfig
from keystone.mcp.reads import View

log = logging.getLogger("keystone.mcp")

KEPT_AT = "kept_at"
"""In a view that was kept: when the server was read."""
SUFFIX = ".json.gz"
DIGITS = 32
"""Of a fingerprint: what a kept read is named by."""


def _whole(view: View) -> bool:
    return view.get("data") is not None and not any(i.get("truncated") for i in (view.get("lists") or {}).values())


class KeptReads:
    """One server's kept reads, a compressed file each, the least recently used going first when they take too much."""

    def __init__(self, server: str, config: KeepConfig, root: Path) -> None:
        self.config = config
        self.folder = (root / config.dir / server).resolve()

    def keeps(self, tool: str) -> bool:
        return any(fnmatchcase(tool, p) for p in self.config.tools) and tool != self.config.changes_with

    def stamp(self, view: View) -> str | None:
        """What the server's data is now, from the answer of the `changes_with` tool; None when it can't be told."""
        data = view.get("data")
        if self.config.fields:
            data = [data.get(f) for f in self.config.fields] if isinstance(data, dict) else None
            if data is None or None in data:
                return None
        return None if data is None else fingerprint(data, DIGITS)

    def key(self, who: Principal, stamp: str, *read: Any) -> str:
        access = [who.workspace, sorted(who.scopes), sorted(who.roles)]
        return fingerprint([list(read), access if self.config.shared else [*access, who.user_id], stamp,
                            datetime.now(UTC).date().isoformat()], DIGITS)

    async def get(self, key: str, read: Callable[[], Awaitable[View]]) -> View:
        """The kept view, or what `read` answers, kept for the next question."""
        from filelock import AsyncFileLock, Timeout

        path = self.folder / f"{key}{SUFFIX}"
        try:
            if (held := await asyncio.to_thread(self._load, path)) is not None:
                return held
            await asyncio.to_thread(self.folder.mkdir, mode=0o700, parents=True, exist_ok=True)
            lock = AsyncFileLock(f"{path}.lock", timeout=self.config.wait_s, run_in_executor=False)
            await lock.acquire()
        except Timeout:
            return await read()
        except OSError as exc:
            log.warning("kept reads can't be used (%s): the server is read without them", type(exc).__name__)
            return await read()
        try:
            if (held := await asyncio.to_thread(self._load, path)) is not None:  # by the reader we waited for
                return held
            view = await read()
            if _whole(view):
                try:
                    await asyncio.to_thread(self._store, path, view)
                except OSError as exc:
                    log.warning("a read couldn't be kept (%s)", type(exc).__name__)
            return view
        finally:
            await lock.release()

    @staticmethod
    def _load(path: Path) -> View | None:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as file:
                view: View = json.load(file)
        except (FileNotFoundError, EOFError, gzip.BadGzipFile, json.JSONDecodeError):
            return None
        os.utime(path)
        return view

    def _store(self, path: Path, view: View) -> None:
        with put_whole(path) as part, gzip.open(part, "wt", encoding="utf-8", compresslevel=6) as file:
            json.dump({**view, KEPT_AT: datetime.now(UTC).isoformat()}, file, default=str)
        self._make_room()

    def _make_room(self) -> None:
        files = []
        for path in self.folder.iterdir():
            if path.suffix == ".lock":  # may be held
                continue
            with suppress(FileNotFoundError):
                found = path.stat()
                files.append((found.st_mtime, found.st_size, path))
        total, oldest = sum(size for _, size, _ in files), time.time() - self.config.days * 86_400
        for used, size, path in sorted(files):
            if used >= oldest and total <= self.config.max_mb * 1_000_000:
                break
            path.unlink(missing_ok=True)
            total -= size
