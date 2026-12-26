"""What a call gives back: the **view** (data, each list's returned/truncated/total, notes) and the **trace**
(request, status, bytes, time). Lists are cut by code with the cut recorded (G4); forbidden fields never leave."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from keystone.core.holding import LIST_TOTAL_KEYS

EMPTY_NOTE = "'{name}' has no rows: no records matched, so report none, not zero"


def strip(value: Any, forbidden: frozenset[str]) -> tuple[Any, set[str]]:
    """`value` without any field named in `forbidden`, at any depth, and the names that were removed."""
    removed: set[str] = set()

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            removed.update(k for k in node if k in forbidden)
            return {k: walk(v) for k, v in node.items() if k not in forbidden}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(value), removed


def _cut_fields(rows: list[Any], fields: list[str], keys: list[str]) -> list[Any]:
    wanted = set(fields) | set(keys) | {"id"}
    return [{k: v for k, v in row.items() if k in wanted} if isinstance(row, dict) else row for row in rows]


@dataclass(frozen=True)
class Cut:
    """The part of each list a caller asked for. `sliced`: the source sent every row, so the page is cut here."""

    limit: int
    start: int = 0
    fields: list[str] | None = None
    sliced: bool = True
    full: int | None = None
    """The most rows the source gives at once, where that left no room for one to spare."""


def make_view(body: Any, cut: Cut, *, keys: list[str] | None = None, forbidden: frozenset[str] = frozenset()
              ) -> dict[str, Any]:
    """The view of an upstream body. A list longer than the page was read with one row to spare, so a cut is exact;
    where there was no room for one, a full page counts as cut unless the source says how many there are."""
    data, removed = strip(body if isinstance(body, dict) else {"rows": body}, forbidden)
    notes = [f"withheld by the source's policy: {', '.join(sorted(removed))}"] if removed else []
    total = next((data[k] for k in LIST_TOTAL_KEYS if isinstance(data.get(k), int)), None)
    lists: dict[str, dict[str, Any]] = {}
    for name, item in list(data.items()):
        if not isinstance(item, list):
            continue
        skip = cut.start if cut.sliced else 0
        rows = item[skip:skip + cut.limit]
        if cut.fields:
            rows = _cut_fields(rows, cut.fields, keys or [])
        data[name] = rows
        reached = cut.start + len(rows)
        known = total if total is not None and total >= reached else len(item) if cut.sliced else None
        more = len(item) > skip + cut.limit or bool(rows and (known or 0) > reached) or (
            known is None and cut.full is not None and len(item) >= cut.full)
        lists[name] = {"returned": len(rows), "truncated": more, "total": known}
        if not item:
            notes.append(EMPTY_NOTE.format(name=name))
    return {"data": data, "lists": lists, "notes": notes}


def trace(method: str, path: str, status: int, size: int, ms: float) -> dict[str, Any]:
    return {"request": f"{method} {path}", "status": status, "bytes": size, "ms": round(ms, 1)}
