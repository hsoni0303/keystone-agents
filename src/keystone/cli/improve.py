"""`keystone improve`: lessons for an agent from the test questions it gets wrong, kept only when they are measured to
help and somebody says so."""

from __future__ import annotations

import getpass
from pathlib import Path
from typing import Annotated, TypeVar

import typer
import yaml

from keystone.agents import Keystone
from keystone.cli.check import ProjectOption, sound_project, with_keystone
from keystone.core.errors import ConfigError
from keystone.evals import Run, Suite
from keystone.evals.reports import MARKS
from keystone.improve import Bench, Improvement, Improvements, Try
from keystone.improve import improve as improved
from keystone.improve.book import shown

T = TypeVar("T")
improve = typer.Typer(help="Lessons for an agent from the test questions it gets wrong.", no_args_is_help=True)


def _lasting(ks: Keystone) -> Improvements:
    if ks.storage is None:
        raise ConfigError("what is found is kept in the project's database, and it has none", fix="add `storage:`")
    return Improvements(ks)


def _ran(name: str, run: Run) -> None:
    typer.echo(f"{MARKS[run.outcome]} {run.case} {run.number} [{name}]  {run.chat.seconds:.0f} s", err=True)


def _tried(one: Try) -> None:
    typer.echo(f"- {one.lesson or '(nothing written)'}\n  for: {one.mistake}\n  {one.outcome()}")


def _as_yaml(found: Improvement) -> str:
    return yaml.safe_dump({"agents": {found.agent: {"lessons": found.lessons}}}, allow_unicode=True, sort_keys=False,
                          width=110)


def _says_kept(agent: str, version: int | None) -> None:
    typer.echo(f"{agent} is at version {version}; `keystone agents rollback {agent} {(version or 1) - 1}` takes the "
               "lessons back")


@improve.command("run")
def run(agent: Annotated[str, typer.Argument(help="the agent that learns")],
        cases: Annotated[Path, typer.Argument(help="a file of cases, or a folder of them")],
        project: ProjectOption = None,
        parallel: Annotated[int | None, typer.Option(min=1, help="runs at once (default: evals.parallel)")] = None,
        at_once: Annotated[bool, typer.Option("--keep", help="give the agent its lessons when they win, without "
                                                             "asking anybody")] = False) -> None:
    """Write lessons, try each, and measure what stays against the agent as it is. Changes nothing without `--keep`.
    Ends with 0 when the agent got better, else 1."""
    async def use(ks: Keystone) -> bool:
        assert ks.project is not None  # it was made from one
        evals = ks.project.section("evals")
        folder = ks.project.root / evals.results
        found = await improved(Bench(ks, agent, Suite.load(cases), ks.project.section("improve"),
                                     parallel or evals.parallel, keep=folder, told=_ran), tried=_tried)
        if found.decision is None:
            typer.echo("no lesson stayed" if found.tries else "nothing to learn from: no test question went wrong, or "
                                                              "nobody could say why")
            return False
        typer.echo(f"{found.decision.verdict}: {'; '.join(found.decision.why)}")
        if not found.better:
            return False
        if ks.storage is None:  # an edit would be gone with this process
            typer.echo(f"\nThere is no `storage:`, so write this into the project yourself:\n\n{_as_yaml(found)}")
            return True
        book = Improvements(ks)
        made = await book.propose(found)
        if at_once:
            _says_kept(agent, (await book.keep(made.id, by=getpass.getuser())).version)
        else:
            typer.echo(f"\n{_as_yaml(found)}\n`keystone improve keep {made.id}` gives them to the agent, "
                       f"`keystone improve drop {made.id}` doesn't")
        return True

    raise typer.Exit(0 if with_keystone(sound_project(project), use) else 1)


Id = Annotated[str, typer.Argument(help="its id, as `keystone improve list` shows it")]


@improve.command("list")
def listed(project: ProjectOption = None) -> None:
    """What was found, the newest first, and what became of it."""
    async def use(ks: Keystone) -> None:
        book = _lasting(ks)
        for one in await book.newest():
            state = one.state if one.state != "open" or book.fits(one) else "open, but the agent was changed since"
            typer.echo(f"{one.id}  {one.made_at:%Y-%m-%d %H:%M}  {one.agent}: {state}"
                       + (f" as version {one.version}" if one.version else ""))
            said = shown(one)
            for line in said["lessons"]:
                typer.echo(f"  - {line}")
            typer.echo(f"  {'; '.join(said['why'])}")

    with_keystone(sound_project(project), use)


@improve.command("keep")
def keep_found(id: Id, project: ProjectOption = None) -> None:
    """Give an agent the lessons that were measured, as a new version of it."""
    async def use(ks: Keystone) -> None:
        kept = await _lasting(ks).keep(id, by=getpass.getuser())
        _says_kept(kept.agent, kept.version)

    with_keystone(sound_project(project), use)


@improve.command("drop")
def drop_found(id: Id, project: ProjectOption = None) -> None:
    """Decide against it: the agent stays as it is."""
    async def use(ks: Keystone) -> None:
        dropped = await _lasting(ks).drop(id, by=getpass.getuser())
        typer.echo(f"dropped; {dropped.agent} stays as it is")

    with_keystone(sound_project(project), use)
