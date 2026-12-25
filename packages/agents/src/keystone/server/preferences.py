"""A person's settings over HTTP: `GET/PATCH/DELETE /preferences`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.core.principal import Principal
from keystone.preferences import PreferenceError, Preferences
from keystone.server.capabilities import PREFERENCES, requires
from keystone.server.errors import refuse_with

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(PREFERENCES))]


class Changed(BaseModel):
    values: dict[str, Any]
    """By name; null goes back to the default."""


def preference_routes(app: FastAPI, keystone: Keystone) -> None:
    """`Preferences` made for the Keystone before are used."""
    preferences: Preferences = keystone.service("preferences", Preferences)
    refuse_with(app, 422, PreferenceError)

    @app.get("/preferences")
    async def shown(person: Person) -> dict[str, Any]:
        """Every setting with what it holds for the caller: enough to show a page of them."""
        values, own = await preferences.of(person), await preferences.set_by(person)
        return {"values": values, "settings": [
            {"name": s.name, "type": s.type, "about": s.about, "options": s.options, "default": s.default,
             "value": values[s.name], "set": s.name in own, "applied": s.applied}
            for s in preferences.settings.values()]}

    @app.patch("/preferences")
    async def change(body: Changed, person: Person) -> dict[str, Any]:
        """All that is given, or nothing where one is refused."""
        return {"values": await preferences.change(person, body.values)}

    @app.delete("/preferences")
    async def reset(person: Person) -> dict[str, Any]:
        await preferences.reset(person)
        return {"values": await preferences.of(person)}
