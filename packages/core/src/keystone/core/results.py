"""The result store: everything tools return in a run, under stable ids, so answers can cite it by reference."""

from __future__ import annotations

import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from keystone.core import ids


def utcnow() -> datetime:
    return datetime.now(UTC)


class ListInfo(BaseModel):
    """Whether a list is whole (G4): how many rows came back, how many there are, and whether it was cut."""

    model_config = ConfigDict(frozen=True)

    returned: int
    total: int | None = None
    truncated: bool = False
    first: str | None = Field(default=None, description="the first rows of a whole list, the rest left out on purpose: "
                                                        "ranked by this column ('-' before it: from the most), or ''")

    @property
    def complete(self) -> bool:
        return not self.truncated and (self.total is None or self.total == self.returned)


class Result(BaseModel):
    """One held result: its value and what code knows about it."""

    id: str
    kind: str = "tool"
    value: Any = None
    units: dict[str, str] = Field(default_factory=dict)
    meanings: dict[str, str] = Field(default_factory=dict)
    lists: dict[str, ListInfo] = Field(default_factory=dict)
    source: str | None = None
    origin: str | None = Field(default=None, description="who published it, as a reader knows them")
    args: dict[str, Any] = Field(default_factory=dict)
    measured_at: datetime | None = Field(default_factory=utcnow, description=(
        "when the data was read; the oldest of what it was made from; none for arithmetic on plain numbers"))
    fresh_at: datetime | None = None
    caveats: list[str] = Field(default_factory=list)
    periods: dict[str, str] = Field(default_factory=dict, description="the period each field covers, in words")
    verified: bool | None = None
    from_code: bool = Field(default=False, description="made from what code written by a model handed back")
    from_outside: bool = Field(default=False, description="made from outside content, whatever its own kind")

    @property
    def outside(self) -> bool:
        """Whether this holds content from outside, which a model may only see fenced (G13)."""
        return self.from_outside or ids.kind(self.kind).outside

    @property
    def is_source(self) -> bool:
        """Whether its words can be quoted. What code written by a model hands back can say anything."""
        return not (self.from_code or ids.kind(self.kind).by_model)


@runtime_checkable
class ResultStore(Protocol):
    """Where a run's results are held. Replace it to keep results elsewhere (a database, a cache)."""

    def new_id(self, kind: str, scope: str = "") -> str: ...
    def put(self, result: Result) -> None: ...
    def get(self, rid: str) -> Result | None: ...
    def ids(self) -> list[str]: ...
    def drop(self, rid: str) -> None: ...
    def dump(self) -> dict[str, dict[str, Any]]: ...
    def load(self, data: dict[str, dict[str, Any]]) -> None: ...
    def take_changes(self) -> dict[str, str | None]: ...
    def mark_changed(self, ids: Iterable[str]) -> None: ...


class InMemoryResultStore:
    """The default store: a dict guarded by a lock. Ids are reserved synchronously, so parallel tool calls in one
    step never take the same id."""

    def __init__(self) -> None:
        self._results: dict[str, Result] = {}
        self._reserved: set[str] = set()
        self._changed: set[str] = set()
        self._lock = threading.Lock()

    def new_id(self, kind: str, scope: str = "") -> str:
        prefix = ids.kind(kind).prefix
        with self._lock:
            taken = [r for r in (*self._results, *self._reserved) if r.rpartition(".")[0] == scope]
            local = f"{prefix}{ids.next_number(prefix, taken)}"
            rid = f"{scope}.{local}" if scope else local
            self._reserved.add(rid)
            return rid

    def put(self, result: Result) -> None:
        with self._lock:
            self._results[result.id] = result
            self._reserved.discard(result.id)
            self._changed.add(result.id)

    def get(self, rid: str) -> Result | None:
        return self._results.get(rid)

    def ids(self) -> list[str]:
        return list(self._results)

    def drop(self, rid: str) -> None:
        with self._lock:
            self._results.pop(rid, None)
            self._reserved.discard(rid)
            self._changed.add(rid)

    def dump(self) -> dict[str, dict[str, Any]]:
        return {rid: r.model_dump(mode="json") for rid, r in self._results.items()}

    def load(self, data: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            for rid, raw in data.items():
                self._results.setdefault(rid, Result.model_validate(raw))

    def take_changes(self) -> dict[str, str | None]:
        """What was put (as JSON) or dropped (None) since this was last asked, by id, in the order of the results."""
        with self._lock:
            changed, self._changed = self._changed, set()
            kept: dict[str, str | None] = {
                rid: r.model_dump_json() for rid, r in self._results.items() if rid in changed}
            return kept | dict.fromkeys(changed - kept.keys())

    def mark_changed(self, ids: Iterable[str]) -> None:
        """These could not be saved: they count as changed again."""
        with self._lock:
            self._changed |= set(ids)


class Results:
    """A store seen from one agent's place in the team: ids are relative to its call prefix. A worker in call
    `sales1` writes and cites `p1`; its parent cites the same result as `sales1.p1`."""

    def __init__(self, store: ResultStore, scope: str = "") -> None:
        self.store = store
        self.scope = scope

    def full(self, rid: str) -> str:
        return f"{self.scope}.{rid}" if self.scope else rid

    def local(self, full_id: str) -> str:
        return full_id[len(self.scope) + 1 :] if self.scope else full_id

    def new_id(self, kind: str) -> str:
        return self.local(self.store.new_id(kind, self.scope))

    def put(self, result: Result) -> Result:
        """Hold `result` (its id local to this view); returns it with its local id."""
        self.store.put(result.model_copy(update={"id": self.full(result.id)}))
        return result

    def add(self, kind: str, value: Any, **fields: Any) -> Result:
        """Reserve an id of `kind` and hold `value` under it. A field no result has is refused here, where it is
        written; one read from storage may come from a newer version."""
        if unknown := fields.keys() - Result.model_fields.keys():
            raise TypeError(f"a result has no {', '.join(sorted(unknown))}")
        return self.put(Result(id=self.new_id(kind), kind=kind, value=value, **fields))

    def get(self, rid: str) -> Result | None:
        found = self.store.get(self.full(rid))
        return found.model_copy(update={"id": rid}) if found else None

    def ids(self) -> list[str]:
        if not self.scope:
            return self.store.ids()
        head = self.scope + "."
        return [self.local(r) for r in self.store.ids() if r.startswith(head)]

    def all(self, kind: str | None = None) -> list[Result]:
        """Every result seen from here, or those of one kind."""
        return [r for rid in self.ids() if (r := self.get(rid)) is not None and kind in (None, r.kind)]

    def __contains__(self, rid: object) -> bool:
        return isinstance(rid, str) and self.store.get(self.full(rid)) is not None

    def child(self, call_id: str) -> Results:
        return Results(self.store, self.full(call_id))
