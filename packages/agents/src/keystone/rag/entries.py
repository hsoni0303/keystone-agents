"""What of a document can be found: its passages, and its tables. A table is found by its title, columns and rows, and
handed over as a table: flattened into text it can't be counted or added up."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import PurePath

from pydantic import BaseModel

from keystone.documents import Document, Table

ROWS_TEXT = 1200
"""Characters of the rows that stand in one entry."""
TABLE_ENTRIES = 40
"""Entries for one table. Of a longer one the first rows are found; it is handed over whole all the same."""


class Entry(BaseModel):
    """One thing that can be found. `shown` is the text to cite; `searched` has what it stands under too."""

    shown: str
    searched: str
    page: int | None = None
    heading: str | None = None
    table: int | None = None
    """Which of the document's tables it is about."""


def _headed(document: str, heading: str | None, text: str) -> str:
    """A passage says little without what it stands under: "It is ten days" of the leave policy."""
    return ". ".join(filter(None, (document, heading))) + "\n" + text


def _of_table(document: str, number: int, table: Table) -> Iterator[Entry]:
    columns = list(dict.fromkeys(k for row in table.rows for k in row))
    about = f"Table: {table.title or 'untitled'}. Columns: {', '.join(columns)}."
    parts = [about]
    for row in table.rows:
        line = "; ".join(f"{k}: {v}" for k, v in row.items() if v not in (None, ""))
        if len(parts[-1]) + len(line) > ROWS_TEXT:
            if len(parts) == TABLE_ENTRIES:
                break
            parts.append("")
        parts[-1] += "\n" + line
    for part in parts:
        yield Entry(shown=about, searched=_headed(document, table.title, part.strip()), page=table.page,
                    heading=table.title, table=number)


def entries_of(name: str, document: Document) -> list[Entry]:
    """Everything of a document that can be found, in its order."""
    title = PurePath(name).stem.replace("-", " ").replace("_", " ")
    found = [Entry(shown=p.text, searched=_headed(title, p.heading, p.text), page=p.page, heading=p.heading)
             for p in document.passages]
    for number, table in enumerate(document.tables):
        found += _of_table(title, number, table)
    return found
