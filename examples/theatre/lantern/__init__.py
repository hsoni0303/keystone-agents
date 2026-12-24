"""The Lantern's data, and the tools its agents read it with. A real theatre would ask its ticket system here; this one
has a small database that is made anew each time, with dates around today."""

from __future__ import annotations

import random
import sqlite3
from datetime import date, datetime, timedelta
from functools import cache
from threading import Lock
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.tools import ToolException

SHOWS = [("The Tempest", "play", "Main house", 180, 24.0), ("Swan Lake for Four", "dance", "Main house", 180, 28.0),
         ("The Paper Whale", "family", "Studio", 60, 12.0), ("Late Jazz", "music", "Studio", 60, 18.0)]
EVENINGS = [(-6, 0), (-5, 1), (-3, 2), (-1, 0), (1, 0), (2, 1), (3, 2), (4, 3), (6, 0), (8, 1), (9, 2), (11, 3),
            (13, 0)]
"""How many days from today, and which show."""
FULL = [0.9, 0.55, 0.8, 0.95, 0.85, 0.35, 0.7, 1.0, 0.6, 0.2, 0.45, 0.5, 0.15]
"""How full each is."""


def today() -> date:
    """The day it is at the theatre, wherever this runs."""
    return datetime.now(ZoneInfo("Europe/London")).date()


ONE_AT_A_TIME = Lock()
"""Agents call tools side by side, and one SQLite connection serves one caller."""


def rows(question: str, *values: Any) -> list[dict[str, Any]]:
    """What the database answers to a question in SQL."""
    with ONE_AT_A_TIME:
        return [dict(row) for row in _database().execute(question, values)]


@cache
def _database() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE performance (id TEXT PRIMARY KEY, show TEXT, kind TEXT, hall TEXT, seats INT, price REAL,
                                  day TEXT, starts TEXT);
        CREATE TABLE booking (ref TEXT PRIMARY KEY, performance TEXT, name TEXT, seats INT, paid REAL, free INT,
                              cancelled TEXT);""")
    chance, number = random.Random(7), 4100  # made-up bookings, the same every time
    names = ["Abara", "Bell", "Costa", "Dahl", "Eriksen", "Farah", "Gupta", "Hughes", "Ito", "Jansen", "Kaya", "Lopez"]
    for n, ((days, which), full) in enumerate(zip(EVENINGS, FULL, strict=True), 1):
        show, kind, hall, seats, price = SHOWS[which]
        day = (today() + timedelta(days=days)).isoformat()
        db.execute("INSERT INTO performance VALUES (?,?,?,?,?,?,?,?)",
                   (f"P{n:02}", show, kind, hall, seats, price, day, "15:00" if kind == "family" else "19:30"))
        left = round(seats * full)
        while left > 0:
            number, some = number + 1, min(left, chance.choice([1, 2, 2, 2, 3, 4]))
            free, off = chance.random() < 0.05, chance.random() < 0.04
            db.execute("INSERT INTO booking VALUES (?,?,?,?,?,?,?)",
                       (f"L-{number}", f"P{n:02}", chance.choice(names), some, 0 if free else some * price, free,
                        today().isoformat() if off else None))
            left -= 0 if off else some
    return db


def performances(days_back: int = 0, days_ahead: int = 14) -> dict[str, Any]:
    """The performances from some days ago until some days from now, with the seats taken and the money they brought."""
    first, last = (today() + timedelta(days=days) for days in (-days_back, days_ahead))
    found = rows("""
        SELECT p.id, p.show, p.kind, p.hall, p.day, p.starts, p.seats,
               coalesce(sum(b.seats) FILTER (WHERE NOT b.free), 0) AS sold,
               coalesce(sum(b.seats) FILTER (WHERE b.free), 0) AS given_away,
               p.seats - coalesce(sum(b.seats), 0) AS left_over, coalesce(sum(b.paid), 0) AS income
        FROM performance p LEFT JOIN booking b ON b.performance = p.id AND b.cancelled IS NULL
        WHERE p.day BETWEEN ? AND ? GROUP BY p.id ORDER BY p.day, p.starts""",
        first.isoformat(), last.isoformat())
    return {"performances": found}


def booking(ref: str) -> dict[str, Any]:
    """One booking by its reference, such as L-4103: who, for what, how many seats, what was paid, and whether it was
    cancelled."""
    found = rows("""
        SELECT b.ref, b.name, b.seats, b.paid, b.cancelled, p.show, p.day, p.starts, p.hall
        FROM booking b JOIN performance p ON p.id = b.performance WHERE b.ref = ?""", ref.strip().upper())
    if not found:
        raise ToolException(f"there is no booking {ref}")
    return found[0]
