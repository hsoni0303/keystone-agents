"""What is in a file, for a page that shows it without the program it belongs to: `?preview=true` on the routes that
give a file. Office files, spreadsheets, PDFs and texts are read as they are for agents, in a process of their own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.responses import JSONResponse

from keystone.core.display import Display, figure
from keystone.documents import ENDINGS, Document, DocumentError, ReadLimits, Table, read_file

MOST_ROWS = 1_000
"""Shown of a table; `total` says how many there are."""


async def preview(path: Path, display: Display, limits: ReadLimits | None = None) -> JSONResponse:
    kind = ENDINGS.get(path.suffix.lower())
    if kind is None or kind == "picture":
        raise DocumentError(f"there is no preview of {path.name}", fix="fetch the file itself")
    return as_shown(await read_file(path, kind, limits), display)


def as_shown(found: Document, display: Display) -> JSONResponse:
    return JSONResponse({"kind": found.kind, "pages": found.pages, "notes": found.left_out(),
            "parts": [p.model_dump() for p in found.passages], "tables": [_table(t, display) for t in found.tables]})


def _table(table: Table, display: Display) -> dict[str, Any]:
    columns = list(table.rows[0]) if table.rows else []
    return {"title": table.title, "page": table.page, "columns": columns, "total": table.total,
            "rows": [["" if row.get(c) is None else figure(row[c], table.units.get(c), display) for c in columns]
                     for row in table.rows[:MOST_ROWS]]}
