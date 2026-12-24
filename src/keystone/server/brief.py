"""A person's brief over HTTP: `GET/PATCH/DELETE /brief`, `POST /brief/sections/{name}`, and `POST /brief/preview` for
one as it would be now."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.brief import Brief, Briefs
from keystone.brief.book import Wish
from keystone.brief.sections import waiting
from keystone.core.display import Display
from keystone.core.principal import Principal
from keystone.server.capabilities import BRIEF, features_on, requires

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(BRIEF))]


class Marked(BaseModel):
    wanted: bool


def _written(brief: Brief | None, display: Display) -> dict[str, Any] | None:
    return None if brief is None else {
        "title": brief.title(display), "text": brief.text(display), **brief.model_dump(mode="json")}


def brief_routes(app: FastAPI, keystone: Keystone, waits: Callable[[Principal], Awaitable[Sequence[Any]]]) -> None:
    """`Briefs` made for the Keystone before are used. `waits`: what waits for a person."""
    briefs: Briefs = keystone.service("brief", Briefs)
    briefs.sources.setdefault("waiting", (BRIEF, waiting(waits)))
    briefs.may = lambda person, feature: feature in features_on(keystone, app.state.config, person)

    async def shown(person: Principal) -> dict[str, Any]:
        kept, at = await briefs.of(person)
        without = kept.without if kept else []
        return {"on": kept is not None, "at": f"{kept.at if kept else briefs.config.at:%H:%M}",
                "every": kept.every if kept else briefs.config.every, "empty": kept.empty if kept else "nothing",
                "next_at": at, "last": _written(kept.last if kept else None, keystone.display), "sections": [
                    {"name": name, "title": title, "wanted": name not in without}
                    for name, title in briefs.config.named(keystone.display).items()]}

    @app.get("/brief")
    async def brief(person: Person) -> dict[str, Any]:
        """Whether they want one, how, when the next one comes, and the last one."""
        return await shown(person)

    @app.patch("/brief")
    async def want(person: Person, body: Wish | None = None) -> dict[str, Any]:
        """They want one from now on; what is given changes, and the rest stays."""
        await briefs.want(person, body)
        return await shown(person)

    @app.delete("/brief")
    async def stop(person: Person) -> dict[str, Any]:
        await briefs.stop(person)
        return await shown(person)

    @app.post("/brief/sections/{name}")
    async def mark(name: str, body: Marked, person: Person) -> dict[str, Any]:
        """A section they do or don't want in the next ones."""
        await briefs.section(person, name, wanted=body.wanted)
        return await shown(person)

    @app.post("/brief/preview")
    async def preview(person: Person) -> dict[str, Any] | None:
        """One as it would be now. Nobody is told."""
        return _written(await briefs.write(person), keystone.display)
