"""The festival's own lists. In a real project these would read a database or a spreadsheet."""

from datetime import date, timedelta
from typing import Any

from keystone.tools import ToolMeta, tool

TODAY = date.today()
FRIDAY = TODAY + timedelta(days=28 + (4 - TODAY.weekday()) % 7)
"""The festival is always about a month away."""
SATURDAY, SUNDAY = FRIDAY + timedelta(days=1), FRIDAY + timedelta(days=2)
SHIFTS = [
    {"shift": "Fri gate", "starts": f"{FRIDAY}T16:00", "hours": 4, "people_needed": 2, "skill": None},
    {"shift": "Fri bar", "starts": f"{FRIDAY}T18:00", "hours": 5, "people_needed": 2, "skill": "licence"},
    {"shift": "Sat first aid", "starts": f"{SATURDAY}T10:00", "hours": 6, "people_needed": 1, "skill": "first aid"},
    {"shift": "Sat gate", "starts": f"{SATURDAY}T10:00", "hours": 6, "people_needed": 2, "skill": None},
    {"shift": "Sat bar", "starts": f"{SATURDAY}T17:00", "hours": 6, "people_needed": 2, "skill": "licence"},
    {"shift": "Sun clear-up", "starts": f"{SUNDAY}T09:00", "hours": 5, "people_needed": 3, "skill": None},
]
PEOPLE: dict[str, tuple[int, list[str], list[str]]] = {
    # most hours, skills, shifts they would like
    "Amal": (10, ["licence"], ["Fri bar", "Sat bar"]),
    "Bea": (12, ["first aid"], ["Sat first aid", "Fri gate"]),
    "Chidi": (11, ["licence"], ["Fri bar", "Sun clear-up"]),
    "Dora": (10, [], ["Sat gate", "Fri gate"]),
    "Emil": (6, ["licence"], ["Sat bar"]),
    "Farah": (11, [], ["Sat gate", "Sun clear-up"]),
    "Goran": (9, ["first aid"], ["Sat first aid", "Fri gate"]),
    "Hana": (10, ["licence"], ["Sat bar", "Fri gate"]),
}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"hours": "quantity:h", "people_needed": "count"}))
def shifts() -> dict[str, Any]:
    """Every shift to fill: when it starts, its hours, how many people it needs, and the skill it asks for."""
    return {"rows": SHIFTS}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"most_hours": "quantity:h"}))
def volunteers() -> dict[str, Any]:
    """Every volunteer: the most hours they can give, and their skills."""
    return {"rows": [{"name": name, "most_hours": most, "skills": ", ".join(skills) or None}
                     for name, (most, skills, _) in PEOPLE.items()]}


@tool(meta=ToolMeta(kind="rows", whole=True))
def wishes() -> dict[str, Any]:
    """Which shifts each volunteer would like: one row for each wish."""
    return {"rows": [{"name": name, "shift": shift} for name, (_, _, liked) in PEOPLE.items() for shift in liked]}
