"""Where memory is kept: a LangGraph store (Postgres with `storage:`, or any other), one namespace for each person and
kind. The person is named by the hash their chats are kept under, so what a chat left is found from the chat alone.
What is kept for one place alone (a binder) stands beside that, under the kind's name and the place's."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from langgraph.store.base import BaseStore

ROOT = "memory"
AT = "@"
PAGE = 200

Value = dict[str, Any]


def now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class Shelf:
    """What is kept of one person, of one kind."""

    store: BaseStore
    owner: str
    kind: str
    place: str = ""
    """What it is kept for alone; empty: for all of the person's chats."""

    @property
    def namespace(self) -> tuple[str, str, str]:
        return ROOT, self.owner, f"{self.kind}{AT}{self.place}" if self.place else self.kind

    def beside(self, name: str) -> Shelf:
        """Another of the person's for the same kind: what it needs to know and does not show."""
        return Shelf(self.store, self.owner, f"{self.kind}-{name}", self.place)

    async def get(self, key: str) -> Value | None:
        found = await self.store.aget(self.namespace, key)
        return dict(found.value) if found is not None else None

    async def put(self, key: str, value: Value) -> None:
        await self.store.aput(self.namespace, key, value, index=False)

    async def drop(self, key: str) -> None:
        await self.store.adelete(self.namespace, key)

    async def all(self, **where: Any) -> dict[str, Value]:
        """Everything on it, or what has these values, by key."""
        return {key: value async for _, key, value in _items(self.store, self.namespace, where)}

    async def clear(self, **where: Any) -> None:
        for key in await self.all(**where):
            await self.drop(key)


async def _items(store: BaseStore, prefix: tuple[str, ...], where: dict[str, Any]
                 ) -> AsyncIterator[tuple[tuple[str, ...], str, Value]]:
    offset = 0
    while True:
        found = await store.asearch(prefix, filter=where or None, limit=PAGE, offset=offset)
        for item in found:
            yield tuple(item.namespace), item.key, dict(item.value)
        if len(found) < PAGE:
            return
        offset += PAGE


async def owners(store: BaseStore, **where: Any) -> set[str]:
    """The people something with these values is kept for."""
    return {namespace[1] async for namespace, _, _ in _items(store, (ROOT,), where)}


async def places(store: BaseStore, owner: str) -> set[str]:
    """What something of the person is kept for alone, and "" for all that is not."""
    found, offset = {""}, 0
    while there := await store.alist_namespaces(prefix=(ROOT, owner), limit=PAGE, offset=offset):
        found |= {namespace[2].partition(AT)[2] for namespace in there}
        offset += PAGE
    return found
