"""`keystone migrate`: bring the tables of the project's database up to date."""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer

from keystone.cli.check import ProjectOption, said_plainly
from keystone.core.project import load_project
from keystone.storage import Storage, StorageConfig
from keystone.storage.database import is_outdated


def migrate(project: ProjectOption = None, only_check: Annotated[bool, typer.Option(
        "--check", help="Change nothing; fail when the tables are not up to date")] = False) -> None:
    """Bring the tables in `storage.url` up to date. What they hold is kept."""
    config: StorageConfig = load_project(project).section("storage")
    if config.url is None:
        typer.echo("This project has no storage.url: nothing to migrate.")
        return
    storage = Storage(config.model_copy(update={"migrate": True}))

    async def bring_up_to_date() -> None:
        await storage.open()
        await storage.close()

    with said_plainly():
        outdated = is_outdated(storage.url) if only_check else asyncio.run(bring_up_to_date())
    typer.echo("The tables are not up to date: run `keystone migrate`." if outdated else "The tables are up to date.")
    raise typer.Exit(1 if outdated else 0)
