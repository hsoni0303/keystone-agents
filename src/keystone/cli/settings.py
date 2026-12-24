"""`keystone settings`: every setting there is, what it takes, its default and what it does."""

from __future__ import annotations

from typing import Annotated

import typer

from keystone.cli.check import ProjectOption
from keystone.core.project import load_project
from keystone.core.reference import markdown


def settings(parts: Annotated[list[str] | None, typer.Argument(help="only these, e.g. mcp files")] = None,
             project: ProjectOption = None) -> None:
    """List every setting of keystone.yaml, as Markdown (with -p, those of the project's plug-ins too)."""
    if project is not None:
        load_project(project, strict=False)
    try:
        typer.echo(markdown(*(parts or ())), nl=False)
    except KeyError as exc:
        typer.echo(f"no such part: {exc.args[0]}", err=True)
        raise typer.Exit(1) from None
