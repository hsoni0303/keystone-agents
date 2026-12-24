"""What is read out of a file: its text in passages that know their page and heading, and its tables as rows."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field

from keystone.core.errors import KeystoneError


class DocumentError(KeystoneError):
    code = "files.unreadable"


def page_list(pages: Iterable[int]) -> str:
    """[1, 2, 3, 5] -> "1-3, 5"."""
    runs: list[list[int]] = []
    for p in sorted(set(pages)):
        if runs and p == runs[-1][1] + 1:
            runs[-1][1] = p
        else:
            runs.append([p, p])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def unseen(pictures: Iterable[int]) -> list[str]:
    """The note on pages with a picture nobody read."""
    return [f"a picture on page {pages} was not read"] if (pages := page_list(pictures)) else []


class Passage(BaseModel):
    text: str
    page: int | None = Field(default=None, description="page or slide, from 1")
    heading: str | None = None


class Table(BaseModel):
    title: str | None = None
    page: int | None = None
    rows: list[dict[str, Any]]
    units: dict[str, str] = Field(default_factory=dict)
    total: int = Field(description="rows in the file; more than `rows` when it was cut")
    columns: int | None = Field(default=None, description="columns in the file, when more than were kept")

    def place(self, number: int) -> str:
        """Which it is, for who has the file. Its title stays out: it is the file's own words, and this stands
        unfenced."""
        return f"table {number}{f' on page {self.page}' if self.page else ''}"

    def left_out(self) -> list[str]:
        """What of it was not kept."""
        kept = len(self.rows[0]) if self.rows else 0
        return [f"only the first {some:,} of {there:,} {what} were read" for some, there, what in (
            (len(self.rows), self.total, "rows"), (kept, self.columns or kept, "columns")) if some < there]


class Document(BaseModel):
    kind: str
    pages: int | None = None
    passages: list[Passage] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list, description="what could not be read, said with every use")
    scans: list[int] = Field(default_factory=list, description="pages that are a picture")
    unruled: list[int] = Field(default_factory=list, description="pages with a table drawn without rules")
    pictures: list[int] = Field(default_factory=list, description="pages with text and a picture nobody read")

    def left_out(self) -> list[str]:
        """What the person who has the file is told of it. The pictures are said with each passage beside one, and not
        with every use of the document."""
        return [*self.notes, *unseen(self.pictures)]
