"""The library's figures and programme. In a real project these would read a database or an API."""

from datetime import date, timedelta
from typing import Any

from langchain_core.tools import ToolException

from keystone.tools import ToolMeta, tool

BRANCHES = {"Harbour": (48210, 1820.5, 6.2), "Old Town": (61877, 2410.0, 5.1), "Riverside": (33004, 990.0, 4.4),
            "Hill Road": (27450, 1105.75, 9.8), "Station": (39120, 1630.0, 7.3)}
BY_KIND = {"Books": (22900, 410), "Films": (3100, -140), "Audiobooks": (1200, 95)}
EVENTS = [
    ("Story hour", "Harbour", "2027-01-09T10:30", 45, 20),
    ("Repair café", "Old Town", "2027-01-16T13:00", 180, 40),
    ("Poetry evening", "Riverside", "2027-01-21T19:00", 90, 60),
    ("Family history, first steps", "Station", "2027-02-02T17:30", 120, 15),
    ("Board games night", "Hill Road", "2027-02-05T18:00", 150, 30),
]
WAITING = [("The Salt Path", 11, 3), ("Emma", 4, 6), ("Klara and the Sun", 9, 2), ("The Overstory", 6, 1),
           ("Persuasion", 5, 2), ("Piranesi", 2, 1)]
OVERDUE = [("L-2207", "Emma", "Harbour", "2026-11-28"), ("L-2214", "Piranesi", "Old Town", "2026-12-03"),
           ("L-2219", "Persuasion", "Station", "2026-12-09"), ("L-2230", "The Overstory", "Harbour", "2026-12-15")]
STAFF = [("Amara Okafor", "Director", None), ("Lena Brandt", "Head of lending", "Amara Okafor"),
         ("Chidi Eze", "Head of collections", "Amara Okafor"), ("Paula Nunes", "Head of programmes", "Amara Okafor"),
         ("Tom Reed", "Desk", "Lena Brandt"), ("Ivy Chan", "Desk", "Lena Brandt"),
         ("Ruth Klein", "Buying", "Chidi Eze"), ("Jan Vos", "Cataloguing", "Chidi Eze"),
         ("Mia Lind", "Children", "Paula Nunes")]
LENDING = """A reader asks for a title at the desk. The desk looks whether a copy is on the shelf. If it is, the desk
lends it. If not, the reader goes on the waiting list, and the desk lends the copy once it comes back. When the loan
ends, the desk checks whether the copy was returned in time. If it was not, the reader gets a reminder, and the desk
checks again. Once it is returned, the copy goes back on the shelf, and the loan is closed."""
EXTENDED: dict[str, date] = {}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.loans": "count", "rows.fines": "money:GBP",
                                                    "rows.late_share": "percent"}))
def branch_figures() -> dict[str, Any]:
    """Loans, fines and the share of loans returned late for each branch, January to August 2026."""
    return {"rows": [{"branch": name, "loans": loans, "fines": fines, "late_share": late}
                     for name, (loans, fines, late) in BRANCHES.items()]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.month": "date", "rows.loans": "count"}))
def monthly_loans() -> dict[str, Any]:
    """Loans by month and kind of item, January to August 2026: of all branches together, and online, which no branch
    counts."""
    return {"rows": [{"month": f"2026-{month:02d}-01", "kind": kind, "loans": first + step * (month - 1)}
                     for kind, (first, step) in BY_KIND.items() for month in range(1, 9)]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.starts": "datetime", "rows.minutes": "quantity:min",
                                                    "rows.places": "count"}))
def events() -> dict[str, Any]:
    """The coming events: what, at which branch, when it starts, how many minutes it takes, and how many places."""
    return {"rows": [{"event": event, "branch": branch, "starts": starts, "minutes": minutes, "places": places}
                     for event, branch, starts, minutes, places in EVENTS]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"rows.waiting": "count", "rows.owned": "count"}))
def waiting_list() -> dict[str, Any]:
    """Titles readers wait for: how many readers wait for each, and how many copies the library owns."""
    return {"rows": [{"title": title, "waiting": waiting, "owned": owned} for title, waiting, owned in WAITING]}


@tool(meta=ToolMeta(kind="rows", whole=True, units={"count": "count", "rows.due": "date"},
                    meanings={"count": "overdue loans"}))
def overdue_loans() -> dict[str, Any]:
    """The loans that are overdue now: how many, and for each its number, title, branch and the day it was due."""
    rows = [{"loan": loan, "title": title, "branch": branch, "due": due} for loan, title, branch, due in OVERDUE
            if loan not in EXTENDED]
    return {"count": len(rows), "rows": rows}


@tool(meta=ToolMeta(risk="write", units={"due": "date"}))
def extend_loan(loan: str, weeks: int) -> dict[str, Any]:
    """Give a reader more time for one overdue loan. `loan`: its number, such as L-2207. `weeks`: from today on."""
    if loan not in {row[0] for row in OVERDUE}:
        raise ToolException(f"no overdue loan {loan}")
    EXTENDED[loan] = date.today() + timedelta(weeks=weeks)
    return {"loan": loan, "due": EXTENDED[loan].isoformat()}


@tool(meta=ToolMeta(kind="rows", whole=True))
def staff() -> dict[str, Any]:
    """Everybody who works at the library: name, role, and the name of who they report to."""
    return {"rows": [{"name": name, "role": role, "reports_to": above} for name, role, above in STAFF]}


@tool
def lending_rules() -> str:
    """How a loan goes, step by step, in the library's own rules."""
    return LENDING
