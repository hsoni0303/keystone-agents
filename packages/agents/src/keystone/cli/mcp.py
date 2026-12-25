"""`keystone mcp`: serve an HTTP API as an MCP server; look at what the tools of a server say about themselves, and
accept it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from difflib import unified_diff
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs, urlparse

import typer
from langchain_core.tools import BaseTool

from keystone.agents import Keystone
from keystone.cli.check import ProjectOption, said_plainly, sound_project
from keystone.core.errors import require_extra
from keystone.core.project import settings_of
from keystone.core.specparts import McpBinding
from keystone.mcp.accepted import Definition, definition

mcp = typer.Typer(help="MCP servers: serve an HTTP API as one, or accept the tools of another.", no_args_is_help=True)
COMES_BACK = "http://127.0.0.1:8765/connected"
"""Where a browser goes after a sign-in for the terminal, unless the app was registered with an address of its own."""
ServerArgument = Annotated[str, typer.Argument(help="Its name under `mcp:` in keystone.yaml")]


@mcp.command("serve")
def serve(service: Annotated[Path, typer.Argument(help="A service folder holding tools.yaml")],
          host: Annotated[str, typer.Option()] = "127.0.0.1",
          port: Annotated[int, typer.Option()] = 8765,
          base_url: Annotated[str | None, typer.Option(help="The upstream API (default: tools.yaml)")] = None) -> None:
    """Serve an HTTP API's read operations as a scoped MCP server at /mcp."""
    require_extra("fastmcp", "mcp-server")
    from keystone.mcp.server.app import serve as run

    run(service, host=host, port=port, base_url=base_url)


async def _offered(ks: Keystone, server: str) -> list[BaseTool]:
    """What the server offers to the agents that use it, or to anybody where none does."""
    bindings = [s.mcp for s in ks.agents.values() if s.mcp and s.mcp.server == server] or [McpBinding(server=server)]
    async with _signed_in(ks, server) as token:
        found = [t for binding in bindings for t in await ks.mcp.offered(binding, token)]
    return list({t.name: t for t in found}.values())


@asynccontextmanager
async def _signed_in(ks: Keystone, server: str) -> AsyncIterator[str | None]:
    """The token of whoever sits at the terminal, for a server that shows its tools to nobody else. It is kept nowhere,
    and given back afterwards. They paste the address they come back to, so the browser may be on another machine."""
    how = ks.mcp.server(server).sign_in
    if how is None:
        yield None
        return
    from keystone.connectors import ConnectorsConfig, oauth
    from keystone.connectors.mcp_server import McpServer

    connector, (config, _) = McpServer(server, ks.mcp.server(server)), settings_of(
        ConnectorsConfig, "connectors", ks.project)
    back = config.redirect_url if how.client_id and config.redirect_url else COMES_BACK
    page = await connector.page(back)
    address, begun = oauth.begin(page, back)
    typer.echo(f"{server} shows its tools only to people who are signed in. Open this address and sign in:\n\n"
               f"  {address}\n\nYour browser then goes to {back}. It doesn't matter if nothing is there.", err=True)
    said = parse_qs(urlparse(await asyncio.to_thread(typer.prompt, "Paste the address it went to", err=True)).query)
    access, _ = await oauth.finish(page, begun, {k: v[0] for k, v in said.items()}, connector.transport)
    try:
        yield access.token
    finally:
        await oauth.revoke(page, access, connector.transport)


def _lines(said: Definition) -> list[str]:
    return [*said.description.splitlines(), *json.dumps(said.parameters, indent=2, ensure_ascii=False).splitlines(),
            *json.dumps(said.hints, indent=2, ensure_ascii=False).splitlines()]


def _show(ks: Keystone, server: str, tools: list[BaseTool]) -> None:
    now, before = {t.name: definition(t) for t in tools}, ks.mcp.accepted.read().get(server)
    for name, state in sorted(ks.mcp.accepted.states(server, tools).items()):
        typer.echo(f"{name}: {state if before is not None else 'never looked at'}")
        if state == "changed" and before is not None:
            diff = unified_diff(_lines(before[name]), _lines(now[name]), "as accepted", "now", lineterm="", n=1)
            typer.echo("\n".join(f"    {line}" for line in diff))
        elif state == "new":
            typer.echo("\n".join(f"    {line}" for line in now[name].description.splitlines()))


@mcp.command("tools")
def tools(server: ServerArgument, project: ProjectOption = None) -> None:
    """Show each tool of a server, and what changed since its tools were accepted."""
    with said_plainly():
        ks = sound_project(project, but=f"mcp.{server}.sign_in")
        _show(ks, server, asyncio.run(_offered(ks, server)))


@mcp.command("accept")
def accept(server: ServerArgument, project: ProjectOption = None) -> None:
    """Accept a server's tools as they describe themselves now. From then on agents get only what still reads so."""
    with said_plainly():
        ks = sound_project(project, but=f"mcp.{server}.sign_in")
        found = asyncio.run(_offered(ks, server))
        _show(ks, server, found)
        ks.mcp.accepted.accept(server, found)
        typer.echo(f"{len(found)} tool(s) of {server} accepted in {ks.mcp.accepted.path}: keep the file with the "
                   "project")
