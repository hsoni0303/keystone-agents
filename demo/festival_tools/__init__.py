"""The festival's figures, its programme and what stall holders wrote. A real project would read a database here."""

import json
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from langchain_core.tools import ToolException

from keystone.tools import ToolMeta, tool

DAYS = {"Friday": (4000, 78, 24.0), "Saturday": (6000, 131, 32.0), "Sunday": (5000, 84, 28.0)}
"""Places, tickets sold on an ordinary day, and the price in pounds."""
SOLD_BEFORE = {"Friday": 620, "Saturday": 1480, "Sunday": 710}
WEEKDAY = (0.8, 0.7, 0.9, 1.1, 1.5, 1.4, 0.6)
STAGES = {"Harbour Stage": 2500, "Tent": 600, "Quay": 350}
PROGRAMME = [
    ("Friday", "18:00", "Harbour Stage", "The Tidal Band", "folk"),
    ("Friday", "19:00", "Tent", "Ode & Ink", "poetry"),
    ("Friday", "20:30", "Harbour Stage", "Marisol Vega", "jazz"),
    ("Friday", "21:00", "Quay", "Fire on the Water", "show"),
    ("Saturday", "11:00", "Quay", "Lantern Workshop", "families"),
    ("Saturday", "14:00", "Tent", "Puppets of Porto", "families"),
    ("Saturday", "17:30", "Harbour Stage", "Northern Brass", "brass"),
    ("Saturday", "20:00", "Harbour Stage", "Kite Season", "pop"),
    ("Saturday", "21:30", "Quay", "Boat Parade", "show"),
    ("Sunday", "11:00", "Tent", "Sea Shanty Choir", "folk"),
    ("Sunday", "13:30", "Harbour Stage", "City Youth Orchestra", "classical"),
    ("Sunday", "16:00", "Harbour Stage", "Marisol Vega & Friends", "jazz"),
]
VOLUNTEERS = {"Gates": (40, 33), "Bar": (28, 28), "First aid": (12, 7), "Stage crew": (24, 21), "Clean-up": (36, 19)}
BUDGET = {"Artists": (68000, 64200), "Stages and sound": (41000, 43850), "Safety": (22000, 15300),
          "Marketing": (12000, 9400), "Volunteers": (6000, 2100)}
CONFIRMED: dict[str, str] = {}


def _starts() -> date:
    """The festival is always the Friday six weeks from now, so that the demo never grows old."""
    ahead = date.today() + timedelta(weeks=6)
    return ahead + timedelta(days=(4 - ahead.weekday()) % 7)


@cache
def _letters() -> dict[str, dict[str, str]]:
    return {one["stall"]: one for one in json.loads((Path(__file__).parent / "applications.json").read_text())}


def _sold(day: str, on: date) -> int:
    step = DAYS[day][1]
    return round(step * WEEKDAY[on.weekday()] * (1 + (on.day % 5 - 2) / 20))


@tool(meta=ToolMeta(kind="rows", whole=True, units={
    "rows.date": "date", "rows.places": "count", "rows.sold": "count", "rows.left": "count",
    "rows.price": "money:GBP", "rows.income": "money:GBP"}))
def ticket_sales() -> dict[str, Any]:
    """Tickets for each day of the festival as of now: places, sold, left, the price of one, and the income so far."""
    now, starts, rows = date.today(), _starts(), []
    for nr, (day, (places, _, price)) in enumerate(DAYS.items()):
        sold = SOLD_BEFORE[day] + sum(_sold(day, now - timedelta(days=ago)) for ago in range(1, 15))
        rows.append({"day": day, "date": (starts + timedelta(days=nr)).isoformat(), "places": places, "sold": sold,
                     "left": places - sold, "price": price, "income": sold * price})
    return {"rows": rows}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.date": "date", "rows.sold": "count"}))
def daily_sales() -> dict[str, Any]:
    """Tickets sold on each of the last two weeks' days, for each day of the festival."""
    days = [date.today() - timedelta(days=ago) for ago in range(14, 0, -1)]
    return {"rows": [{"date": on.isoformat(), "day": day, "sold": _sold(day, on)} for on in days for day in DAYS]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.starts": "datetime", "rows.places": "count"}))
def programme() -> dict[str, Any]:
    """Who plays when and where: day, start, stage, act, kind, and how many people fit at the stage."""
    days = list(DAYS)
    return {"rows": [{"day": day, "starts": f"{_starts() + timedelta(days=days.index(day))}T{at}", "stage": stage,
                      "act": act, "kind": kind, "places": STAGES[stage]} for day, at, stage, act, kind in PROGRAMME]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.needed": "count", "rows.found": "count",
                                                    "rows.missing": "count"}))
def volunteers() -> dict[str, Any]:
    """Volunteers for each team: how many are needed, found, and still missing."""
    return {"rows": [{"team": team, "needed": needed, "found": found, "missing": needed - found}
                     for team, (needed, found) in VOLUNTEERS.items()]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.planned": "money:GBP", "rows.spent": "money:GBP",
                                                    "rows.left": "money:GBP"}))
def budget() -> dict[str, Any]:
    """What each part of the festival may cost, what is spent, and what is left; below zero is overspent."""
    return {"rows": [{"part": part, "planned": planned, "spent": spent, "left": planned - spent}
                     for part, (planned, spent) in BUDGET.items()]}


@tool(meta=ToolMeta(kind="rows", whole=True))
def applications() -> dict[str, Any]:
    """Who asked for a stall: the stall's name and whether it is confirmed. What each needs stands in its letter."""
    return {"rows": [{"stall": stall, "status": CONFIRMED.get(stall, "open")} for stall in _letters()]}


@tool(meta=ToolMeta(origin="Letter"))
def read_application(stall: str) -> str:
    """The letter of one stall holder: what they sell, how much power they need, their insurance. `stall`: its name."""
    if stall not in _letters():
        raise ToolException(f"no application of '{stall}'; the names are those of `applications`")
    return _letters()[stall]["letter"]


@tool(meta=ToolMeta(risk="write"))
def confirm_stall(stall: str) -> dict[str, str]:
    """Give a stall its place at the festival and tell its holder. `stall`: its name."""
    if stall not in _letters():
        raise ToolException(f"no application of '{stall}'")
    CONFIRMED[stall] = "confirmed"
    return {"stall": stall, "status": "confirmed"}
