"""`keystone ask "question"`: one question, the checked answer on stdout."""

from __future__ import annotations

from typing import Annotated, Any

import typer

from keystone.cli.check import ProjectOption, sound_project
from keystone.core.question import actions_of
from keystone.observability import observe


def _waits_for(waiting: Any) -> str:
    """What the person is asked: a question with its options, or the actions that need their yes."""
    if actions := actions_of(waiting):
        return "\n\n".join(a["description"] for a in actions)
    if not isinstance(waiting, dict) or "question" not in waiting:
        return str(waiting)
    return "\n".join([waiting["question"], *(f"- {option}" for option in waiting.get("options") or [])])


def ask(question: Annotated[str, typer.Argument(help="The question")],
        agent: Annotated[str | None, typer.Option("--agent", "-a", help="Which agent (default: the entry)")] = None,
        user: Annotated[str, typer.Option("--user", "-u")] = "cli",
        project: ProjectOption = None) -> None:
    """Ask a question and print the answer."""
    ks = sound_project(project)
    observe(ks)
    reply = ks.ask_sync(question, agent=agent, user=user)
    if reply.is_waiting:
        typer.echo("\n\n".join(map(_waits_for, reply.waiting)))
        typer.echo("\nIt waits for your answer. `keystone dev` asks you, and goes on.", err=True)
        raise typer.Exit(2)
    typer.echo(reply.text)
    for request in reply.requests:
        typer.echo(f"Drafted for you to send: {request['title']} ({request['id']})")
    for artifact in reply.artifacts:
        for file in artifact["files"]:
            typer.echo(f"{artifact['title']}: {ks.file(reply.thread_id, artifact['id'], file['name'])}")
    if reads := reply.spent.get("reads"):
        typer.echo(f"Cost: {reads} ({reply.spent['tokens']:,} tokens)", err=True)
