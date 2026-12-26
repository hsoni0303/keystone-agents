"""A file of a person's folder, and what is known of it."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from keystone.core.errors import KeystoneError

_PART = r"[^\W_][\w .,()&+'-]{0,99}"
_PATH = re.compile(rf"{_PART}(?:/{_PART}){{0,4}}")
NOT_KEPT = (".desktop",)
"""Endings of files that a desktop would start when they are opened."""


class FolderError(KeystoneError):
    code = "folder.refused"


class Kept(BaseModel):
    """What is known of a file."""

    path: str
    size: int
    by: str | None = Field(default=None, description="the agent that wrote it; none: the person")
    how: Literal["person", "data", "text", "program"] = Field(description=(
        "`data`: held results written down; `program`: made by a command; `text`: written by an agent"))
    source: str | None = Field(default=None, description="data: where its figures come from")
    as_of: datetime | None = Field(default=None, description="data: the time they are from")
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    thread: str | None = None
    shared: bool = Field(default=False, description="a text that the person and their agents both write on")
    from_code: bool = False
    from_outside: bool = False
    sha256: str

    def last_by(self, agent: str | None, thread: str | None) -> bool:
        """Whether this agent wrote it last, in this chat: then it knows what stands there."""
        return self.by is not None and (self.by, self.thread) == (agent, thread)


def tidy(path: str) -> str:
    """The path of a file as it is kept: a few folders deep, and never out of the person's own."""
    cleaned = path.strip().removeprefix("./").removeprefix("files/")
    if not _PATH.fullmatch(cleaned) or cleaned.endswith((" ", ".", *NOT_KEPT)):
        raise FolderError(f"'{path[:120]}' can't be a file's name here", fix=(
            "use letters, digits, spaces and - _ . in it, with at most four folders, such as reports/loans.csv"))
    return cleaned


def as_csv(rows: list[Any]) -> bytes:
    columns = list(dict.fromkeys(name for row in rows for name in row))
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows([[_cell(row.get(name)) for name in columns] for row in rows])
    return out.getvalue().encode()


def _cell(value: Any) -> Any:
    return json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, dict | list) else value


def kept_as(path: str, data: bytes, **about: Any) -> Kept:
    return Kept(path=tidy(path), size=len(data), sha256=hashlib.sha256(data).hexdigest(), **about)
