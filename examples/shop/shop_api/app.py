"""The shop's HTTP API: what a real business would already run. keystone doesn't call it directly; the MCP server
built from its OpenAPI contract and `mcp/tools.yaml` does, offering agents only the reads.

    uvicorn shop_api.app:app --port 9180          # from examples/shop

It serves the same fixed sample data as `shop_tools/data.py`, so answers can be checked.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from shop_tools import data

Period = Literal["this_week", "last_week"]

app = FastAPI(title="Shop API", version="1.0.0",
              description="Sales, customer service and returns for a three-store home-goods shop.")


def _or_404(found: dict[str, Any]) -> dict[str, Any]:
    if "error" in found:
        raise HTTPException(status_code=404, detail=found["error"])
    return found


@app.get("/sales-by-store", summary="Revenue and orders per store for a week.")
def sales_by_store(period: Period = "this_week") -> dict[str, Any]:
    return _or_404(data.sales_by_store(period))


@app.get("/top-products", summary="Best-selling products this week, by revenue.")
def top_products(limit: int = 5) -> dict[str, Any]:
    return data.top_products(limit)


@app.get("/support-tickets", summary="Support tickets per category: opened, closed, first-reply hours, satisfaction.")
def support_tickets(period: Period = "this_week") -> dict[str, Any]:
    return _or_404(data.support_tickets(period))


@app.get("/returns-by-product", summary="Units returned and money refunded per product this week.")
def returns_by_product() -> dict[str, Any]:
    return data.returns_by_product()


class Refund(BaseModel):
    sku: str
    amount: float


@app.post("/refunds", summary="Record a refund.")
def record_refund(refund: Refund) -> dict[str, Any]:
    """A write: tools.yaml leaves it out, and the MCP server's read-only client would refuse it anyway."""
    return {"recorded": refund.model_dump()}


@app.delete("/tickets/{ticket_id}", summary="Delete a support ticket.")
def delete_ticket(ticket_id: str) -> dict[str, Any]:
    """Destructive: never a tool."""
    return {"deleted": ticket_id}
