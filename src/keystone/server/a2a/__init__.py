"""Agents served to other agents over A2A (`a2a.serve`, extra `a2a`). Each has under its path:

- `GET /.well-known/agent-card.json`: its card, for everybody. With one agent served, it is at the server's root too;
- `POST /jsonrpc` and `/rest/...`: A2A 1.0 (and 0.3) as JSON-RPC and as REST;
- `GET /files/{context}/{artifact}/{name}`: a file it made that was too large for its answer.

Everything but the card wants a known caller and a person's token (`keystone.server.a2a.who`)."""

from __future__ import annotations

import math

import httpx
from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.server.routes import create_jsonrpc_routes, create_rest_routes
from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from keystone.a2a.config import WELL_KNOWN
from keystone.a2a.push import Push
from keystone.core.errors import ConfigError
from keystone.server.a2a.desk import Desk
from keystone.server.a2a.files import file_route
from keystone.server.a2a.handler import Context, Handler
from keystone.server.a2a.who import Door
from keystone.server.auth import DevAuth
from keystone.server.starting import Starts

__all__ = ["Desk", "a2a_routes"]


def a2a_routes(app: FastAPI, starts: Starts, *, push_transport: httpx.AsyncBaseTransport | None = None) -> list[Desk]:
    """Serve the agents of `a2a.serve` to others. `push_transport`: where the end of a task is sent through, when not
    straight over the network."""
    config = starts.keystone.a2a
    if isinstance(app.state.auth, DevAuth):
        raise ConfigError("agents can't be served to others with server.auth: dev, which believes whoever says who "
                          "they are", fix="set server.auth: {impl: pkg.mod:Provider}, which checks the person's token")
    if unknown := sorted(set(config.serve) - set(starts.keystone.agents)):
        raise ConfigError(f"a2a.serve names unknown agents: {', '.join(unknown)}")
    push = Push(config.push_networks, push_transport)
    desks = [Desk(app, starts.keystone, agent, config, app.state.config, starts.runs, starts, app.state.reach,
                  starts.chats, push) for agent in config.serve]
    for desk in desks:
        app.mount(config.path(desk.agent), _served(desk))
    if len(desks) == 1:
        app.router.routes.append(_card(desks[0]))
    return desks


def _served(desk: Desk) -> Starlette:
    handler, grace = Handler(desk), math.ceil(desk.server.stop_seconds)
    rpc = create_jsonrpc_routes(handler, "/jsonrpc", Context(), enable_v0_3_compat=True, shutdown_grace_period=grace)
    rest = create_rest_routes(handler, Context(), enable_v0_3_compat=True, path_prefix="/rest",
                              shutdown_grace_period=grace)
    asked = [*rpc, *(route for route in rest if isinstance(route, Route)), file_route(desk)]  # no tenants here
    return Starlette(routes=[_card(desk), Mount("/", Door(Starlette(routes=asked), desk))])


def _card(desk: Desk) -> Route:
    async def card(request: Request) -> JSONResponse:
        return JSONResponse(agent_card_to_dict(desk.card(request)))

    return Route(WELL_KNOWN, card)
