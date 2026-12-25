"""What people have set for themselves: one record for each person, of what they changed and nothing else."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from keystone.storage.database import Storage


class PreferenceStore(Protocol):
    async def get(self, owner: str) -> dict[str, Any]:
        """What the person has set."""
        ...

    async def set(self, owner: str, values: Mapping[str, Any]) -> dict[str, Any]:
        """Change these and leave the others; None takes one away. Returns what is set now."""
        ...

    async def clear(self, owner: str) -> None: ...


def _changed(before: Mapping[str, Any], values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in {**before, **values}.items() if v is not None}


class PreferencesHere:
    """Kept in this process."""

    def __init__(self) -> None:
        self._kept: dict[str, dict[str, Any]] = {}

    async def get(self, owner: str) -> dict[str, Any]:
        return dict(self._kept.get(owner, {}))

    async def set(self, owner: str, values: Mapping[str, Any]) -> dict[str, Any]:
        self._kept[owner] = _changed(self._kept.get(owner, {}), values)
        return dict(self._kept[owner])

    async def clear(self, owner: str) -> None:
        self._kept.pop(owner, None)


class LastingPreferences:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def get(self, owner: str) -> dict[str, Any]:
        row = await self.storage.row("SELECT body FROM keystone_preference WHERE owner = %s", (owner,))
        return dict(row["body"]) if row else {}

    async def set(self, owner: str, values: Mapping[str, Any]) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        given = {k: v for k, v in values.items() if v is not None}
        gone = [k for k, v in values.items() if v is None]
        row = await self.storage.row(
            "INSERT INTO keystone_preference AS p (owner, body) VALUES (%s, %s) ON CONFLICT (owner) DO UPDATE "
            "SET body = (p.body || EXCLUDED.body) - %s::text[] RETURNING body", (owner, Jsonb(given), gone))
        return dict(row["body"]) if row else {}

    async def clear(self, owner: str) -> None:
        await self.storage.do("DELETE FROM keystone_preference WHERE owner = %s", (owner,))
