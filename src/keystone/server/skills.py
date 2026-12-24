"""Skills over HTTP, for their person: `GET/POST /skills`, `GET/PATCH/DELETE /skills/{id}`, and
`POST /threads/{thread_id}/skill`, which writes one down from a chat for them to read and add."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.core.principal import Principal
from keystone.server.capabilities import SKILLS, requires
from keystone.server.chats import Chats
from keystone.server.errors import refuse_with
from keystone.skills import Draft, SkillError, Skills
from keystone.storage import Skill

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(SKILLS))]


class Changed(BaseModel):
    name: str | None = None
    when: str | None = None
    text: str | None = None
    on: bool | None = None


def _shown(skill: Skill) -> dict[str, Any]:
    return skill.model_dump(mode="json", exclude={"owner"})


def skill_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    """`Skills` made for the Keystone before are used."""
    skills: Skills = keystone.service("skills", Skills)
    refuse_with(app, 422, SkillError)

    @app.get("/skills")
    async def listed(person: Person) -> dict[str, Any]:
        """By name, those that are off too."""
        return {"skills": [_shown(s) for s in await skills.all(person)]}

    @app.post("/skills")
    async def add(body: Draft, person: Person) -> dict[str, Any]:
        return _shown(await skills.add(person, body.name, body.when, body.text))

    @app.post("/threads/{thread_id}/skill")
    async def from_chat(thread_id: str, person: Person) -> Draft:
        """How the work in this chat was done, as a skill to read, change and add. It is not kept yet."""
        return await skills.draft(person, (await chats.one(person, thread_id)).thread)

    @app.get("/skills/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return _shown(await skills.get(person, id))

    @app.patch("/skills/{id}")
    async def change(id: str, body: Changed, person: Person) -> dict[str, Any]:
        return _shown(await skills.change(person, id, **body.model_dump()))

    @app.delete("/skills/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        await skills.delete(person, id)
        return {"deleted": True}
