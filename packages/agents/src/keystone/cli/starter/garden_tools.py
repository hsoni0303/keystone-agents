"""What the agent can look up: plain functions that return JSON. The model reads the docstring to know when to use one,
and cites what comes back by reference, so no figure is ever typed by it. Read your own data here."""

from typing import Any

PLOTS = [
    {"plot": "A1", "square_metres": 40, "gardener": "Ines"},
    {"plot": "A2", "square_metres": 25, "gardener": None},
    {"plot": "B1", "square_metres": 60, "gardener": None},
    {"plot": "B2", "square_metres": 35, "gardener": "Tomas"},
]


def plots(free: bool | None = None) -> dict[str, Any]:
    """The garden's plots with their size and who has them. free: true for those nobody has, false for the others."""
    rows = [p for p in PLOTS if free is None or (p["gardener"] is None) == free]
    return {"rows": rows, "total_rows": len(rows)}
