"""`keystone judges`: the project's judges grade the answers a server left for them, in a process of their own."""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer

from keystone.agents import Keystone
from keystone.cli.check import ProjectOption, said_plainly, sound_project
from keystone.core.errors import ConfigError
from keystone.observability import Observability, observe
from keystone.observability.chores import Chore


def judges(project: ProjectOption = None,
           watch: Annotated[bool, typer.Option("--watch", help="Go on until stopped (default: once)")] = False) -> None:
    """Have `observability.judges` grade the answers that are due."""
    with said_plainly():
        ks = sound_project(project)
        observed = observe(ks)
        if observed is None or observed.grading is None:
            raise ConfigError("the project has no `observability.judges`", fix="name its rules there")
        if ks.storage is None:
            raise ConfigError("the answers are in the server's own memory", fix="give the project a `storage:`")
        asyncio.run(_graded(ks, observed, watch))


async def _graded(ks: Keystone, observed: Observability, watch: bool) -> None:
    async def once() -> None:
        typer.echo(f"{await observed.grade()} grade(s)")

    try:
        if watch and observed.config.judges is not None:
            await Chore("grading answers", observed.config.judges.every_seconds, once).watch()
        else:
            await once()
    finally:
        await ks.close()
