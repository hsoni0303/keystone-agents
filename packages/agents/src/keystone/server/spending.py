"""What a person's questions used, over HTTP: `GET /spending`, their day with its limit and their days before, and
`GET /threads/{id}/spending`, one chat of theirs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Query

from keystone.core.principal import Principal, thread_key
from keystone.server.capabilities import SPENDING, requires

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(SPENDING))]


def spending_routes(app: FastAPI, keystone: Keystone) -> None:
    @app.get("/spending")
    async def spending(person: Person, days: Annotated[int, Query(ge=1, le=366)] = 30) -> dict[str, Any]:
        return await keystone.spending.of_person(keystone.context(person), days)

    @app.get("/threads/{thread_id}/spending")
    async def of_chat(thread_id: str, person: Person) -> dict[str, Any]:
        return await keystone.spending.of_chat(thread_key(person, thread_id))
