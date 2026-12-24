"""What the right answers are, worked out from the bookings themselves and not by the tools the agents use."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

from lantern import rows, today


def ahead(days: int = 14) -> dict[str, Any]:
    """The performances from today on: which sells worst by share of seats, and what all have left."""
    last = (today() + timedelta(days=days)).isoformat()
    shows = rows("SELECT * FROM performance WHERE day BETWEEN ? AND ?", today().isoformat(), last)
    sold: Counter[str] = Counter()
    taken: Counter[str] = Counter()
    for b in rows("SELECT * FROM booking WHERE cancelled IS NULL"):
        taken[b["performance"]] += b["seats"]
        sold[b["performance"]] += 0 if b["free"] else b["seats"]
    worst = min(shows, key=lambda p: sold[p["id"]] / p["seats"])
    studio = [p for p in shows if p["hall"] == "Studio"]
    return {"worst": worst["show"], "worst_sold": sold[worst["id"]], "worst_left": worst["seats"] - taken[worst["id"]],
            "studio_left": sum(p["seats"] - taken[p["id"]] for p in studio)}


def bought(ref: str) -> dict[str, Any]:
    """What a booking holds."""
    [booked] = rows("SELECT seats, paid FROM booking WHERE ref = ?", ref)
    return booked
