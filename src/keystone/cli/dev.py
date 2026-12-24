"""`keystone dev`: talk to a project in the terminal. The run's events print as they happen; a question the run asks
is put to you; saving keystone.yaml (or a file under agents/, knowledge/ or the packs) reloads it before the next
question, and a broken edit keeps the last good version running."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer

from keystone.agents import Keystone, Reply
from keystone.cli.check import ProjectOption, project_problems, report, sound_project
from keystone.core.events import Event, subscribe
from keystone.core.project import SPLIT_DIRS
from keystone.core.question import actions_of
from keystone.core.settings import RuntimeSettings
from keystone.observability import observe

SHOWN: dict[str, Callable[[dict[str, Any]], str]] = {
    "agent.started": lambda d: f"{d.get('agent')} started",
    "delegation.started": lambda d: f"-> {d.get('member')} ({d.get('call_id')}): {d.get('need', '')[:80]}",
    "delegation.finished": lambda d: f"<- {d.get('member')} ({d.get('call_id')}): {d.get('status')}",
    "plan.updated": lambda d: f"plan v{d.get('version')}: {len((d.get('plan') or {}).get('steps', []))} step(s)",
    "route.chosen": lambda d: f"routed to {d.get('member')}",
    "answer.refused": lambda d: f"answer refused: {len(d.get('problems', []))} problem(s)",
    "report.refused": lambda d: f"report refused: {len(d.get('problems', []))} problem(s)",
    "context.cleared": lambda d: "old results cleared to make room",
}


def _watched(root: Path, packs: list[str]) -> dict[Path, float]:
    files = [root / "keystone.yaml", root / ".env"]
    for folder in [*SPLIT_DIRS, *packs]:
        directory = root / folder
        if directory.is_dir():
            files += [p for p in directory.rglob("*") if p.is_file()]
    return {f: f.stat().st_mtime for f in files if f.exists()}


def _show(event: Event) -> None:
    line = SHOWN.get(event.type)
    if line is not None:
        indent = "  " * (event.call_id or "").count(".") + ("  " if event.call_id else "")
        typer.secho(f"  {indent}{line(event.data)}", fg=typer.colors.BRIGHT_BLACK)


async def _turn(ks: Keystone, question: str, thread: str, agent: str | None) -> Reply:
    reply = await ks.ask(question, agent=agent, user="dev", thread_id=thread)
    while reply.is_waiting:
        reply = await ks.resume({i: _answer(waiting) for i, waiting in reply.interrupts.items()}, user="dev",
                                thread_id=thread, agent=agent)
    return reply


def _answer(waiting: Any) -> Any:
    """The person's answer to a question, or their decision on each action that waits for approval."""
    if actions := actions_of(waiting):
        return {"decisions": [{"type": "approve" if typer.confirm(f"! {a['description']}\nRun it?", default=False)
                               else "reject"} for a in actions]}
    prompt = waiting.get("question") if isinstance(waiting, dict) and "question" in waiting else str(waiting)
    options = waiting.get("options") if isinstance(waiting, dict) else None
    return typer.prompt(f"? {prompt}" + (f" [{' / '.join(options)}]" if options else ""))


def _same_chat(ks: Keystone) -> dict[str, Any]:
    """What a reloaded project needs to go on with the chat: nothing when a database has it."""
    return {"checkpointer": ks.builder.checkpointer} if ks.storage is None else {}


def dev(project: ProjectOption = None,
        agent: Annotated[str | None, typer.Option("--agent", "-a", help="Which agent (default: the entry)")] = None
        ) -> None:
    """Talk to the project's agents in the terminal; edits reload between questions."""
    ks = sound_project(project)
    observe(ks)
    root = (Path(project) if project else RuntimeSettings().project).resolve()
    root = root if root.is_dir() else root.parent
    packs = ks.project.config.packs if ks.project else []
    seen = _watched(root, packs)
    thread = uuid.uuid4().hex
    unsubscribe = subscribe(_show)
    typer.echo(f"keystone dev: {ks.agent(agent).name}. Ask a question; /new starts over, /quit leaves.")
    runner = asyncio.Runner()
    try:
        while True:
            question = typer.prompt(">", prompt_suffix=" ").strip()
            if question in ("/quit", "/exit"):
                return
            if question == "/new":
                thread = uuid.uuid4().hex
                continue
            now = _watched(root, packs)
            if now != seen:
                seen = now
                fresh, problems = project_problems(project, **_same_chat(ks))
                if fresh is None or any(p.severity == "error" for p in problems):
                    report(problems)
                    typer.echo("Kept the last good version.")
                else:
                    runner.run(ks.close())
                    ks = fresh
                    observe(ks)
                    typer.echo("Reloaded.")
            reply = runner.run(_turn(ks, question, thread, agent))
            typer.echo(reply.text)
    finally:
        runner.run(ks.close())
        runner.close()
        unsubscribe()
