"""The versions of edited agents, in the database. Every change has the number after the last one's, so of two people
who change something at once only one can add theirs, and one number tells a server whether anything changed."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from keystone.core.settings import given as given_here
from keystone.core.specdoc import read_doc, spec_doc
from keystone.core.specstore import SpecVersion
from keystone.storage.database import Storage
from keystone.storage.shared import as_json

COLUMNS = "revision, name, version, spec, base, restores, created_at, created_by, note"
# ruff: noqa: S608 - the only text put into these queries is the constant above


class LastingSpecs:
    def __init__(self, storage: Storage, given: Callable[[str], Any] = given_here) -> None:
        """`given` finds what `env:NAME` and `secret:name` stand for: an agent is kept with these, not their values."""
        self.storage = storage
        self.given = given

    async def revision(self) -> int:
        (found,) = await self.storage.rows("SELECT coalesce(max(revision), 0) AS last FROM keystone_agent_version")
        return int(found["last"])

    async def latest(self) -> list[SpecVersion]:
        return await self._read(f"SELECT DISTINCT ON (name) {COLUMNS} FROM keystone_agent_version "
                                "ORDER BY name, version DESC", ())

    async def versions(self, name: str) -> list[SpecVersion]:
        return await self._read(f"SELECT {COLUMNS} FROM keystone_agent_version WHERE name = %s ORDER BY version",
                                (name,))

    async def add(self, version: SpecVersion, after: int) -> bool:
        document = as_json(spec_doc(version.spec)) if version.spec is not None else None
        return bool(await self.storage.do(
            f"INSERT INTO keystone_agent_version ({COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (after + 1, version.name, version.version, document, version.base, version.restores,
             version.created_at, version.created_by, version.note)))

    async def _read(self, query: str, values: tuple[Any, ...]) -> list[SpecVersion]:
        return [self._version(row) for row in await self.storage.rows(query, values)]

    def _version(self, row: dict[str, Any]) -> SpecVersion:
        document = row.pop("spec")
        try:
            return SpecVersion(**row, spec=read_doc(row["name"], document, self.given) if document else None)
        except ValueError as exc:
            return SpecVersion(**row, unreadable=f"version {row['version']} can't be read by this release: {exc}")
