"""The shop's sample data and read tools. Each tool returns plain JSON; keystone holds it and the model cites it by
reference. Swap these for your own API calls (or an MCP server) and nothing else changes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

STORES = {"N01": "North", "S01": "South", "E01": "East"}
CATEGORIES = {"BIL": "Billing", "RET": "Returns and refunds", "ACC": "Account and login", "PRD": "Product questions"}

SALES = {
    "this_week": {"N01": (18_420.0, 212), "S01": (12_310.5, 158), "E01": (9_870.0, 121)},
    "last_week": {"N01": (17_150.0, 204), "S01": (13_020.0, 166), "E01": (8_940.5, 117)},
}

PRODUCTS = [
    {"sku": "LMP-01", "product": "Arc floor lamp", "revenue": 6_480.0, "units": 54},
    {"sku": "SOF-02", "product": "Two-seat sofa", "revenue": 5_990.0, "units": 10},
    {"sku": "RUG-07", "product": "Wool rug 160x230", "revenue": 4_212.0, "units": 27},
    {"sku": "MUG-12", "product": "Stoneware mug", "revenue": 1_536.0, "units": 192},
    {"sku": "SHF-03", "product": "Oak wall shelf", "revenue": 1_380.0, "units": 23},
]

# category: (opened, closed, median first-response hours, satisfied share %)
TICKETS = {
    "this_week": {"BIL": (34, 31, 3.5, 82.0), "RET": (58, 49, 6.0, 71.5), "ACC": (21, 21, 1.5, 90.0),
                  "PRD": (40, 36, 4.0, 86.5)},
    "last_week": {"BIL": (29, 30, 4.0, 80.0), "RET": (44, 41, 5.0, 75.0), "ACC": (25, 24, 2.0, 88.0),
                  "PRD": (37, 37, 3.5, 85.0)},
}

RETURNS = [
    {"sku": "LMP-01", "product": "Arc floor lamp", "returned_units": 9, "refunded": 1_080.0,
     "top_reason": "shade cracked"},
    {"sku": "MUG-12", "product": "Stoneware mug", "returned_units": 14, "refunded": 112.0,
     "top_reason": "colour not as pictured"},
    {"sku": "RUG-07", "product": "Wool rug 160x230", "returned_units": 2, "refunded": 312.0,
     "top_reason": "changed mind"},
    {"sku": "SOF-02", "product": "Two-seat sofa", "returned_units": 0, "refunded": 0.0, "top_reason": None},
    {"sku": "SHF-03", "product": "Oak wall shelf", "returned_units": 1, "refunded": 60.0,
     "top_reason": "too small"},
]


def _days(period: str) -> dict[str, str]:
    """Monday to today, or the same days of the week before. Today is that of UTC, as in packs/shop/display.yaml."""
    today = datetime.now(UTC).date() - timedelta(days=0 if period == "this_week" else 7)
    return {"from": (today - timedelta(days=today.weekday())).isoformat(), "to": today.isoformat()}


def sales_by_store(period: str = "this_week") -> dict[str, Any]:
    """Revenue and orders per store. period: this_week (Monday to today) or last_week (the same days of the
    week before, so that the two can be compared)."""
    if period not in SALES:
        return {"error": f"period must be one of {', '.join(SALES)}"}
    rows = [{"store": STORES[s], "revenue": r, "orders": o} for s, (r, o) in SALES[period].items()]
    return {"period": period, **_days(period), "rows": rows, "total_revenue": round(sum(r["revenue"] for r in rows), 2),
            "total_orders": sum(r["orders"] for r in rows)}


def top_products(limit: int = 5) -> dict[str, Any]:
    """Best-selling products this week, by revenue."""
    rows = sorted(PRODUCTS, key=lambda p: -float(p["revenue"]))[:limit]  # type: ignore[arg-type]
    return {"period": "this_week", **_days("this_week"), "rows": rows, "total_rows": len(PRODUCTS)}


def support_tickets(period: str = "this_week") -> dict[str, Any]:
    """Support tickets opened and closed per category, with the median hours to a first reply and the share of
    surveyed customers who were satisfied. period: this_week (Monday to today) or last_week (the same days
    of the week before, so that the two can be compared)."""
    if period not in TICKETS:
        return {"error": f"period must be one of {', '.join(TICKETS)}"}
    rows = [{"category": CATEGORIES[c], "opened": o, "closed": d, "first_response_hours": h, "satisfaction": s}
            for c, (o, d, h, s) in TICKETS[period].items()]
    return {"period": period, **_days(period), "rows": rows, "total_opened": sum(r["opened"] for r in rows),
            "total_closed": sum(r["closed"] for r in rows)}


def returns_by_product() -> dict[str, Any]:
    """Units returned and money refunded per product this week, with the reason customers gave most often."""
    return {"period": "this_week", **_days("this_week"), "rows": RETURNS, "total_rows": len(RETURNS),
            "total_refunded": round(sum(float(r["refunded"]) for r in RETURNS), 2)}  # type: ignore[arg-type]
