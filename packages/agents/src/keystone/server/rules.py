"""A person's standing rules over HTTP: `GET/POST /rules`, `DELETE /rules/{id}`, and `GET /rules/actions`, what rules
can be about. Nothing an agent does reaches these."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from keystone.core.check import team
from keystone.core.errors import NotFoundError
from keystone.core.principal import Principal, public_thread
from keystone.core.ruling import May, Rule, RuleError
from keystone.core.tooling import meta_of, parameters_of
from keystone.server.capabilities import RULES, requires
from keystone.server.config import served_agents
from keystone.server.errors import refuse_with

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(RULES))]


class New(BaseModel):
    tool: str
    may: May
    where: dict[str, str | int | float | bool] = Field(default_factory=dict)


def _shown(rule: Rule) -> dict[str, Any]:
    return rule.model_dump(mode="json", exclude={"owner"}) | {"chat": public_thread(rule.chat) if rule.chat else None}


def _arguments(tool: BaseTool) -> list[str]:
    return list(parameters_of(tool).get("properties", {}))


def rule_routes(app: FastAPI, keystone: Keystone) -> None:
    refuse_with(app, 422, RuleError)

    def actions() -> dict[str, tuple[BaseTool, bool]]:
        """The tools of every agent served and its team, and whether each waits for a yes."""
        found: dict[str, tuple[BaseTool, bool]] = {}
        for entry in served_agents(keystone, app.state.config):
            for spec in team(entry, keystone.agents):
                for tool in keystone.builder.tools_for(spec):
                    if meta_of(tool).kind != "keystone":
                        waits = tool.name in spec.approval or meta_of(tool).approval == "required"
                        found[tool.name] = (tool, waits or found.get(tool.name, (tool, False))[1])
        return found

    @app.get("/rules")
    async def listed(person: Person) -> list[dict[str, Any]]:
        return [_shown(r) | {"counts": r.may != "allow" or keystone.rules.may_allow(r.tool)}
                for r in await keystone.rules.all(person)]

    @app.get("/rules/actions")
    async def about(person: Person) -> list[dict[str, Any]]:
        """Each tool, whether it waits for a yes without a rule, and what the person may choose."""
        return [{"tool": name, "description": tool.description, "arguments": _arguments(tool), "waits": waits,
                 "may": [*(["allow"] if waits and keystone.rules.may_allow(name) else []), "ask", "never"]}
                for name, (tool, waits) in sorted(actions().items())]

    @app.post("/rules")
    async def make(body: New, person: Person) -> dict[str, Any]:
        """A rule for a tool, or for its calls with these arguments. It takes the place of the one before."""
        there = actions()
        if body.tool not in there:
            raise NotFoundError(f"no action '{body.tool}'")
        if unknown := sorted(set(body.where) - set(_arguments(there[body.tool][0]))):
            raise RuleError(f"'{body.tool}' has no argument '{unknown[0]}'")
        return _shown(await keystone.rules.make(person, body.tool, body.may, body.where))

    _one_routes(app, keystone)


def _one_routes(app: FastAPI, keystone: Keystone) -> None:
    @app.post("/rules/{id}/keep")
    async def keep(id: str, person: Person) -> dict[str, Any]:
        """A rule found in what they said in a chat counts everywhere from now on. Deleting it dismisses it."""
        return _shown(await keystone.rules.keep(person, id))

    @app.delete("/rules/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        await keystone.rules.delete(person, id)
        return {"deleted": True}
