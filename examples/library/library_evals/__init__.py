"""What is true of the library, for its evals. A real project would ask its database here, by a way of its own: a truth
that calls the agent's tool can't tell when the tool is wrong."""

from __future__ import annotations

from typing import Any

from library_tools import BRANCHES, BY_KIND, EVENTS, OVERDUE, WAITING


def branches(more_than: int = 0) -> dict[str, Any]:
    """The branches with more loans than that, most loans first."""
    most = sorted(BRANCHES, key=lambda name: -BRANCHES[name][0])
    return {"loans": sum(b[0] for b in BRANCHES.values()), "fines": sum(b[1] for b in BRANCHES.values()),
            "names": [name for name in most if BRANCHES[name][0] > more_than], "all": most,
            "latest": max(BRANCHES, key=lambda name: BRANCHES[name][2]),
            "late_share": max(b[2] for b in BRANCHES.values())}


def loans_in(month: int) -> dict[str, Any]:
    """The loans of one month of 2026, by kind of item."""
    by_kind = {kind: first + step * (month - 1) for kind, (first, step) in BY_KIND.items()}
    return {**by_kind, "all": sum(by_kind.values())}


def scarce_titles(waiting_more_than: int) -> list[dict[str, Any]]:
    return [{"title": title, "waiting": waiting, "owned": owned} for title, waiting, owned in WAITING
            if waiting > waiting_more_than]


def overdue(branch: str) -> dict[str, Any]:
    rows = [row for row in OVERDUE if row[2] == branch]
    return {"count": len(rows), "loans": [row[0] for row in rows], "all": [row[0] for row in OVERDUE]}


def programme() -> dict[str, Any]:
    longest = max(EVENTS, key=lambda event: event[3])
    return {"longest": longest[0], "minutes": longest[3], "places": sum(event[4] for event in EVENTS)}
