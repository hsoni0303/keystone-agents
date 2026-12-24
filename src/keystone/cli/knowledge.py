"""`keystone knowledge`: a project's collections of documents, kept up to date and tried out."""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer

from keystone.cli.check import ProjectOption, project_problems, report, said_plainly
from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.documents import unseen
from keystone.rag import Collection, Found, Knowledge, Updated

knowledge = typer.Typer(help="The collections of documents agents search.", no_args_is_help=True)
SHOWN = 300


def _knowledge(project: ProjectOption) -> Knowledge:
    ks, problems = project_problems(project)
    if ks is None or not ks.knowledge:
        report(problems)
        typer.echo("there is nothing under `knowledge:`", err=True)
        raise typer.Exit(1)
    return ks.knowledge


async def _update(one: Collection, again: bool) -> Updated:
    return await one.update(again=again, said=lambda name: typer.echo(f"  reading {name}"))


@knowledge.command("update")
def update(names: Annotated[list[str] | None, typer.Argument(help="collections (default: all with sources)")] = None,
           project: ProjectOption = None,
           again: Annotated[bool, typer.Option("--again", help="read every file anew")] = False) -> None:
    """Read what is new or changed in the sources, and drop what is gone."""
    held = _knowledge(project)
    failed = False
    for name in names or [n for n in held if held.config[n].sources]:
        typer.echo(name)
        try:
            done = asyncio.run(_update(held.collection(name), again))
        except KeystoneError as exc:
            typer.echo(f"  {exc}", err=True)
            failed = True
            continue
        typer.echo(f"  {len(done.added)} added, {len(done.changed)} changed, {len(done.removed)} removed, "
                   f"{len(done.unchanged)} as they were")
        for document, why in done.failed.items():
            typer.echo(f"  not read: {document}: {why}", err=True)
        failed = failed or bool(done.failed)
    raise typer.Exit(1 if failed else 0)


@knowledge.command("status")
def status(project: ProjectOption = None) -> None:
    """What is indexed."""
    held = _knowledge(project)
    for name in held:
        if not held.config[name].sources:
            typer.echo(f"{name}: searched by its own retriever")
            continue
        documents = held.collection(name).index.documents()
        typer.echo(f"{name}: {len(documents)} documents")
        for one in documents.values():
            typer.echo(f"  {one.name}, read {one.read_at:%Y-%m-%d %H:%M}" + "".join(
                f"; {n}" for n in [*one.notes, *unseen(one.pictures)]))


@knowledge.command("search")
def search(name: Annotated[str, typer.Argument(help="the collection")],
           question: Annotated[str, typer.Argument(help="what to look for")], project: ProjectOption = None,
           role: Annotated[list[str] | None, typer.Option(help="search as somebody with this role")] = None) -> None:
    """What an agent would be given for a question."""
    held = _knowledge(project)

    async def found() -> Found:
        who = Principal(user_id="console", roles=frozenset(role or []))
        return await held.collection(name).search(question, who)

    with said_plainly():
        result = asyncio.run(found())
    for n, hit in enumerate(result.hits, 1):
        place = f"{hit.document}" + (f", page {hit.page}" if hit.page else "")
        rows = f" [table of {len(hit.table.rows)} rows]" if hit.table else ""
        close = " (only comes close)" if hit.helps is False else ""
        typer.echo(f"{n}. {place}{rows}{close}\n   {' '.join(hit.text.split())[:SHOWN]}")
    for note in result.notes:
        typer.echo(f"note: {note}")
    if not result.hits:
        typer.echo("nothing answers that")
