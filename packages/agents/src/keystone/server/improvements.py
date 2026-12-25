"""What `keystone improve run` found to make agents better, for the roles in `server.agent_editors`:
`GET /improvements`, `GET /improvements/{id}`, `POST /improvements/{id}/keep`, `POST /improvements/{id}/drop`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from keystone.improve.book import DecidedError, Improvements, found_in, shown
from keystone.server.errors import refuse_with
from keystone.server.specs import Editor

if TYPE_CHECKING:
    from keystone.agents import Keystone


def improvement_routes(app: FastAPI, keystone: Keystone) -> None:
    improvements: Improvements = keystone.service("improvements", Improvements)
    refuse_with(app, 409, DecidedError)

    @app.get("/improvements")
    async def listed(_: Editor) -> dict[str, Any]:
        """The newest first. `fits`: whether the agent is still the one that was measured; else it can't be kept."""
        return {"improvements": [shown(one) | {"fits": improvements.fits(one)} for one in await improvements.newest()]}

    @app.get("/improvements/{id}")
    async def one(id: str, _: Editor) -> dict[str, Any]:
        """With each lesson that was tried and, once kept, how the agent's answers did before and since."""
        found = await improvements.get(id)
        since = await improvements.since(found)
        return shown(found) | {
            "fits": improvements.fits(found), "marks": since.model_dump() if since else None,
            "tries": [t.model_dump(mode="json") | {"outcome": t.outcome()} for t in found_in(found).tries]}

    @app.post("/improvements/{id}/keep")
    async def keep(id: str, person: Editor) -> dict[str, Any]:
        """The agent gets the lessons as a new version, on every server; `POST /agents/specs/{name}/rollback` takes
        them back."""
        return shown(await improvements.keep(id, by=person.user_id))

    @app.post("/improvements/{id}/drop")
    async def drop(id: str, person: Editor) -> dict[str, Any]:
        return shown(await improvements.drop(id, by=person.user_id))
