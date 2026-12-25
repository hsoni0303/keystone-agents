"""Pages of a list, the last changed first: `next` says where a page ended, and `?after=` goes on from there."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Depends

from keystone.server.errors import Refused
from keystone.storage.shared import PAGE, Place

MOST = 200


@dataclass
class Page:
    """`?limit=` and `?after=` of a request."""

    limit: int = PAGE
    after: str | None = None

    @property
    def size(self) -> int:
        return min(max(self.limit, 1), MOST)

    async def of[T](self, read: Callable[..., Awaitable[list[T]]], at: Callable[[T], Place]
                    ) -> tuple[list[T], str | None]:
        """What `read(limit=, after=)` gives for this page, and its `next`. `at`: the place of an entry in the list."""
        limit = self.size
        found = await read(limit=limit + 1, after=place(self.after) if self.after else None)
        return found[:limit], cursor(*at(found[limit - 1])) if len(found) > limit else None


Paged = Annotated[Page, Depends()]


def cursor(at: datetime, id: str) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()} {id}".encode()).decode()


def place(after: str) -> Place:
    try:
        when, _, id_ = base64.urlsafe_b64decode(after.encode()).decode().partition(" ")
        at = datetime.fromisoformat(when)
        if at.tzinfo is None:
            raise ValueError("a time without its zone")
    except (ValueError, binascii.Error) as exc:
        raise Refused(422, "page.unknown", "`after` is the `next` of the page before") from exc
    return at, id_
