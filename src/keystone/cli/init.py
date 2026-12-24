"""`keystone init`: a small project that works, to change into one's own."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer

STARTER = ("keystone.yaml", "garden_tools.py", "cases.yaml")
IGNORED = "var/\nresults/\n.env\n__pycache__/\n"
"""What a project leaves behind when it runs, or holds in secret."""


def init(folder: Annotated[Path, typer.Argument(help="Where to; made if it isn't there")] = Path(),
         model: Annotated[str, typer.Option(help="The model's name at its server")] = "Qwen/Qwen3-32B",
         base_url: Annotated[str, typer.Option(help="The model server's address")] = "http://localhost:8000/v1",
         ) -> None:
    """Write a small working project: one agent, one tool, two test questions."""
    given = {name: files("keystone.cli").joinpath("starter", name).read_text("utf-8") for name in STARTER}
    given["keystone.yaml"] = given["keystone.yaml"].replace("{{model}}", model).replace("{{base_url}}", base_url)
    if there := [name for name in given if (folder / name).exists()]:
        typer.echo(f"{', '.join(there)} already there in {folder.resolve()}: nothing was written.", err=True)
        raise typer.Exit(1)
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / ".gitignore").exists():
        given[".gitignore"] = IGNORED
    for name, text in given.items():
        (folder / name).write_text(text, "utf-8")
        typer.echo(folder / name)
    where = "" if folder == Path() else f" -p {folder}"
    typer.echo(f"\nNext: keystone check{where}, then: keystone ask{where} \"Which plots are free?\"")
