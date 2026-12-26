"""`keystone check`: every problem in a project at once, each with where it is and how to fix it."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, TypeVar

import typer

from keystone.agents import Keystone
from keystone.brief import brief_problems
from keystone.cli.extras import extra_problems
from keystone.connectors import connector_problems
from keystone.core.errors import ConfigError, KeystoneError, Problem
from keystone.core.project import load_project
from keystone.observability import observability_problems
from keystone.own_agents import own_agent_problems
from keystone.standing import look_back_problems, standing_problems

T = TypeVar("T")
ProjectOption = Annotated[Path | None, typer.Option("--project", "-p", help="keystone.yaml or its folder")]


def project_problems(path: Path | None, **options: Any) -> tuple[Keystone | None, list[Problem]]:
    try:
        project = load_project(path, strict=False)
    except ConfigError as exc:
        return None, exc.problems or [exc.as_problem()]
    ks = Keystone.from_project(project, check=False, **options)
    return ks, [*ks.problems(), *extra_problems(project), *standing_problems(ks), *observability_problems(ks),
                *connector_problems(ks), *brief_problems(ks), *own_agent_problems(ks), *look_back_problems(ks)]


def report(problems: list[Problem]) -> int:
    errors = [p for p in problems if p.severity == "error"]
    for problem in problems:
        typer.echo(f"{problem.severity}: {problem}", err=problem.severity == "error")
    typer.echo(f"{len(errors)} error(s), {len(problems) - len(errors)} warning(s)")
    return 1 if errors else 0


def sound_project(path: Path | None, but: str | None = None) -> Keystone:
    """The project, once nothing in it is wrong; otherwise the command says what is, and ends. `but`: the setting that
    this command is there to put right."""
    ks, problems = project_problems(path)
    problems = [p for p in problems if but is None or p.location is None or p.location.path != but]
    if ks is None or any(p.severity == "error" for p in problems):
        raise typer.Exit(report(problems))
    return ks


@contextmanager
def said_plainly() -> Iterator[None]:
    """What keystone refuses ends the command with its words, not with a traceback."""
    try:
        yield
    except KeystoneError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


def with_keystone(ks: Keystone, use: Callable[[Keystone], Awaitable[T]]) -> T:
    """What `use` finds, with the agents as they are now; the Keystone is closed afterwards."""
    async def used() -> T:
        try:
            await ks.refresh()
            return await use(ks)
        finally:
            await ks.close()

    with said_plainly():
        return asyncio.run(used())


def check(project: ProjectOption = None) -> None:
    """Check keystone.yaml, its agents and its packs."""
    _, problems = project_problems(project)
    raise typer.Exit(report(problems))
