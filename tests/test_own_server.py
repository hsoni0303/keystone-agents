"""What a project adds to the server, and what the server says of itself and its answers."""

from typing import Any

import httpx
from fastapi import FastAPI

from keystone.agents import Keystone
from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.core.sources import named_sources
from keystone.core.specs import Worker
from keystone.models.scripted import ScriptedChatModel
from keystone.server import create_app
from keystone.server.agui import cited
from keystone.server.config import ServerConfig
from keystone.testing.serving import running


def hours(app: FastAPI, keystone: Any) -> None:
    @app.get("/hours")
    async def told() -> dict[str, Any]:
        return {"open": "ten to four", "agents": list(keystone.agents)}


async def test_routes_of_a_project_stand_beside_the_others() -> None:
    keystone = Keystone([Worker(name="desk", description="d", tools=["make_artifact"])],
                        models={"main": ScriptedChatModel()}, artifacts={"keep_days": 7})
    async with running(create_app(keystone, ServerConfig(routes=[f"{__name__}:hours"]))) as url, \
            httpx.AsyncClient(base_url=url, timeout=10) as http:
        assert (await http.get("/hours")).json() == {"open": "ten to four", "agents": ["desk"]}
        found = {c["id"]: c for c in (await http.get("/capabilities")).json()}
        assert (found["artifacts"]["on"], found["artifacts"]["keep_days"]) == (True, 7)


def test_a_figure_says_what_it_means_and_a_source_who_published_it() -> None:
    ctx = RunContext()
    held = hold(ctx, {"loans": 40}, source="city_figures", meanings={"loans": "books lent, renewals left out"},
                origin="City statistics office")
    ref = f"{held.id}.loans"
    assert cited({"figures": {ref: "40"}}, ctx.results)[0]["meaning"] == "books lent, renewals left out"
    assert [s.name for s in named_sources([ref], ctx.results)] == ["City statistics office"]
