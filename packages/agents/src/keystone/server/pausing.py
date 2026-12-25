"""`POST /pause` and `POST /resume`: everything that works for a person without them, held at once."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from pydantic import BaseModel

from keystone.channels import Channels
from keystone.core.principal import Principal
from keystone.server.auth import Person
from keystone.server.capabilities import STANDING, features_on
from keystone.server.chats import Chats
from keystone.server.reaching import Reach
from keystone.standing import Standing

if TYPE_CHECKING:
    from keystone.agents import Keystone


class Pausing(BaseModel):
    stop: bool = False
    """Also stop what is being worked on now, in the chats of standing agents and those that agents opened."""


def pausing_routes(app: FastAPI, keystone: Keystone, chats: Chats, reach: Reach) -> None:
    standing: Standing = keystone.services["standing"]
    channels: Channels = keystone.services["channels"]

    async def without_them(person: Principal) -> list[str]:
        """Stop what works now in chats the person didn't begin."""
        standing_chats = {a.chat for a in await standing.every(person)}
        working = [(c, s) for c, s in await chats.recent(person) if s.status == "working"]
        store = await channels.store()
        placed = await asyncio.gather(*(store.placed(c.thread) for c, _ in working))
        stopped = []
        for (chat, summary), place in zip(working, placed, strict=True):
            if chat.id in standing_chats or (place is not None and place.by_agent):
                await reach.cancel((chat.thread, str(summary.run_id)))
                stopped.append(chat.id)
        return stopped

    async def on(person: Principal) -> bool:
        await keystone.refresh()
        return STANDING in features_on(keystone, app.state.config, person)

    @app.post("/pause")
    async def pause(person: Person, body: Pausing | None = None) -> dict[str, Any]:
        """Which standing agents were paused, and the chats whose work was stopped."""
        paused = await standing.pause_all(person) if await on(person) else []
        return {"paused": [a.id for a in paused],
                "stopped": await without_them(person) if body is not None and body.stop else []}

    @app.post("/resume")
    async def resume(person: Person) -> dict[str, Any]:
        """Go on with those that `POST /pause` paused, from now: what was missed is not made up for."""
        return {"resumed": [a.id for a in await standing.resume_all(person)] if await on(person) else []}
