"""`keystone serve`: the project's agents over AG-UI."""

from __future__ import annotations

import math
from ipaddress import ip_address
from typing import Annotated, Any

import typer

from keystone.cli.check import ProjectOption, sound_project
from keystone.core.errors import require_extra
from keystone.core.settings import RuntimeSettings
from keystone.observability.observer import observing

TIME_TO_SAY_SO = 5
"""Seconds between stopping the last runs and closing their streams."""


def _only_here(host: str) -> bool:
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def serve(host: Annotated[str | None, typer.Option(help="Address to listen on (default: server.host)")] = None,
          port: Annotated[int | None, typer.Option(help="Port (default: server.port)")] = None,
          project: ProjectOption = None) -> None:
    """Serve the project's agents over AG-UI (any AG-UI client can be the frontend)."""
    uvicorn = require_extra("uvicorn", "server")
    from keystone.server import create_app
    from keystone.server.calls.line import MOST_BYTES
    from keystone.server.config import server_config

    ks = sound_project(project)
    config = server_config(ks)
    if config.auth == "dev" and not _only_here(host or config.host):
        typer.echo("warning: `server.auth` is `dev`, which believes whoever says who they are, and other machines can "
                   "reach this address: anybody can ask, and read, as anybody. Set `server.auth` to a provider of "
                   "yours before people use it.", err=True)
    typer.echo(f"Serving {', '.join(config.agents or ks.entry)} over AG-UI at "
               f"http://{host or config.host}:{port or config.port}/agents/<name>")
    app = create_app(ks, config)

    class Server(uvicorn.Server):  # type: ignore[misc,name-defined]  # imported only when serving
        def handle_exit(self, sig: int, frame: Any) -> None:
            app.state.runs.drain()  # from the signal on, not once the last stream has closed
            super().handle_exit(sig, frame)

    logs: dict[str, Any] = {"log_config": None, "access_log": False} if observing(ks).logs is not None else {}
    Server(uvicorn.Config(app, host=host or config.host, port=port or config.port,
                          log_level=RuntimeSettings().log_level, **logs,
                          ws_max_size=MOST_BYTES, ws_per_message_deflate=False,
                          timeout_graceful_shutdown=math.ceil(config.stop_seconds) + TIME_TO_SAY_SO)).run()
