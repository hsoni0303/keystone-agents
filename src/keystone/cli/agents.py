"""`keystone agents`: the versions of agents edited while the app runs, and the way back from a bad one."""

from __future__ import annotations

import getpass
from collections.abc import Awaitable, Callable
from typing import Annotated, TypeVar

import typer

from keystone.agents import Keystone
from keystone.cli.check import ProjectOption, project_problems, report, with_keystone

T = TypeVar("T")
agents = typer.Typer(help="Agents edited while the app runs (kept with `storage:`).", no_args_is_help=True)
NameArgument = Annotated[str, typer.Argument(help="the agent")]


def _with_storage(project: ProjectOption, use: Callable[[Keystone], Awaitable[T]]) -> T:
    ks, problems = project_problems(project)
    if ks is None or ks.storage is None:
        report(problems)
        typer.echo("there is no `storage:`, so no edit outlives the app", err=True)
        raise typer.Exit(1)

    return with_keystone(ks, use)


@agents.command("versions")
def versions(name: NameArgument, project: ProjectOption = None) -> None:
    """Who changed an agent, when and why; `*` marks the version in use."""
    async def read(ks: Keystone) -> None:
        in_use = ks.registry.current(name).version if name in ks.agents else None
        for one in await ks.versions(name):
            when = f" {one.created_at:%Y-%m-%d %H:%M}" if one.created_at else ""
            back = f" (back to {one.restores})" if one.restores is not None else ""
            note = f": {one.note}" if one.note else ""
            mark = "*" if one.version == in_use else " "
            typer.echo(f"{mark} {one.version}{when} {one.created_by or 'somebody'}{back}{note}")

    _with_storage(project, read)


@agents.command("rollback")
def rollback(name: NameArgument,
             version: Annotated[int, typer.Argument(help="the version to bring back; 0 is the files' own")],
             project: ProjectOption = None, note: Annotated[str | None, typer.Option(help="why")] = None) -> None:
    """Bring an earlier version back, on every running server."""
    saved = _with_storage(project, lambda ks: ks.roll_back(name, version, by=getpass.getuser(), note=note))
    typer.echo(f"{name} is at version {saved.version}, which brings back {version}")
