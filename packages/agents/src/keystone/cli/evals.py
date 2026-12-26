"""`keystone eval`: run a project's evals, compare two versions of it on them, and measure the model that judges."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from keystone.agents import Keystone
from keystone.cli.check import ProjectOption, report
from keystone.core.errors import ConfigError, KeystoneError
from keystone.core.principal import Principal
from keystone.core.project import Project, load_project
from keystone.evals import (
    Evaluation,
    Labels,
    Local,
    Results,
    Run,
    Server,
    Suite,
    accept,
    as_data,
    as_junit,
    as_text,
    calibrate,
    compare,
    compared,
    run_sides,
    to_label,
)
from keystone.evals.calibration import measured, remember
from keystone.evals.reports import MARKS, agreed
from keystone.evals.reviewing import Fault, counted, ids_in, to_draft, with_drafts
from keystone.evals.running import problems_of
from keystone.observability import observe

evals = typer.Typer(help="Cases with what a right answer must hold, run against the agents.", no_args_is_help=True)
NOW = "now"
"""The project as it stands."""

CasesArgument = Annotated[Path, typer.Argument(help="a file of cases, or a folder of them")]
RunsOption = Annotated[int | None, typer.Option("--runs", min=1, help="runs of each case (default: the file's)")]
ParallelOption = Annotated[int | None, typer.Option("--parallel", min=1, help="runs at once (default: evals.parallel)")]
OnlyOption = Annotated[list[str] | None, typer.Option("--only", help="only the cases with this id or tag")]
AgentOption = Annotated[str | None, typer.Option("--agent", "-a", help="who is asked where a case names nobody")]
TokenOption = Annotated[str | None, typer.Option("--token-env", help="the environment variable with a server's token")]


@contextmanager
def _problems_told() -> Iterator[None]:
    """What keystone refuses ends the command with its problems and 2: 1 says that an answer was wrong."""
    try:
        yield
    except KeystoneError as exc:
        report(exc.problems if isinstance(exc, ConfigError) and exc.problems else [exc.as_problem()])
        raise typer.Exit(2) from None


def _suite(cases: Path, only: list[str] | None, agent: str | None) -> Suite:
    suite = Suite.load(cases)
    suite = suite.only(only) if only else suite
    return suite.model_copy(update={"agent": agent}) if agent else suite


def _keystone(project: Project) -> Keystone:
    """The project with nothing it would keep: chats, drafts and memory are gone with the process."""
    return Keystone.from_project(project, storage=None)


def _server(url: str, token_env: str | None) -> Server:
    if token_env is None:
        return Server(url)
    if not (token := os.environ.get(token_env)):
        raise ConfigError(f"{token_env} is not set")
    return Server(url, headers={"Authorization": f"Bearer {token}"})


def _side(which: str, suite: Suite, base: Keystone, path: Path | None, token_env: str | None) -> Evaluation:
    """What a name stands for: the project as it is, a variant that the suite describes, or a running server. The
    project as it is judges them all."""
    if which.startswith(("http://", "https://")):
        return Evaluation.of(base, target=_server(which, token_env))
    if which == NOW:
        return Evaluation.of(base)
    if which not in suite.variants:
        raise ConfigError(f"'{which}' is no variant, and no address of a server",
                          fix=f"variants: {', '.join(suite.variants) or 'none'}; '{NOW}' is the project as it is")
    return Evaluation.of(base, target=Local(_keystone(load_project(path, changes=suite.variants[which])), which))


def _told(name: str, run: Run) -> None:
    side = "" if name == NOW else f" [{name}]"
    typer.echo(f"{MARKS[run.outcome]} {run.case} {run.number}{side}  {run.chat.seconds:.0f} s", err=True)


async def _run(suite: Suite, names: list[str], project: Project, *, path: Path | None, runs: int | None,
               parallel: int | None, token_env: str | None, keep: bool) -> dict[str, Results]:
    config, base = project.section("evals"), _keystone(project)
    sides = {name: _side(name, suite, base, path, token_env) for name in names}
    try:
        return await run_sides(suite, sides, runs=runs, parallel=parallel or config.parallel, told=_told,
                               keep=project.root / config.results if keep else None)
    finally:
        for side in sides.values():
            if isinstance(side.target, Local):
                await side.target.keystone.close()


def _write(file: Path | None, text: str) -> None:
    if file is not None:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")


@evals.command("run")
def run(cases: CasesArgument, project: ProjectOption = None, runs: RunsOption = None, parallel: ParallelOption = None,
        only: OnlyOption = None, agent: AgentOption = None,
        on: Annotated[str, typer.Option("--on", help="a variant of the file, or a server's address "
                                                     "(default: the project as it is)")] = NOW,
        token_env: TokenOption = None,
        to_json: Annotated[Path | None, typer.Option("--json", help="write a report as JSON")] = None,
        junit: Annotated[Path | None, typer.Option(help="write a report as JUnit XML")] = None,
        keep: Annotated[bool, typer.Option(help="keep the results in evals.results")] = True) -> None:
    """Run the cases. Ends with 0 when enough passed, 1 when not, 2 when too little could be run to say."""
    with _problems_told():
        suite, base = _suite(cases, only, agent), load_project(project)
        found = asyncio.run(_run(suite, [on], base, path=project, runs=runs, parallel=parallel, token_env=token_env,
                                 keep=keep))[on]
        judged = measured(base.root / base.section("evals").results, found.judge)
    typer.echo(as_text(found, measured=judged))
    _write(to_json, json.dumps(as_data(found, measured=judged), indent=2, ensure_ascii=False) + "\n")
    _write(junit, as_junit(found))
    raise typer.Exit({True: 0, False: 1, None: 2}[found.summary().ok])


def _beside(a: Results, b: Results, names: tuple[str, str], tried: int, to_json: Path | None) -> int:
    found, decision = compare(a, b, names=names), accept(a, b, tried=tried)
    typer.echo(compared(found, decision))
    _write(to_json, json.dumps({"comparison": found.model_dump(mode="json"), "decision": decision.model_dump()},
                               indent=2) + "\n")
    return 0 if decision else 1


TriedOption = Annotated[int, typer.Option("--tried", min=1, help="how many changes were tried on these cases so far")]
CompareJson = Annotated[Path | None, typer.Option("--json", help="write the comparison as JSON")]


@evals.command("ab")
def ab(cases: CasesArgument, b: Annotated[str, typer.Option("--b", help="the change: a variant of the file, or a "
                                                                        "server's address")],
       a: Annotated[str, typer.Option("--a", help="what it is compared with (default: the project as it is)")] = NOW,
       project: ProjectOption = None, runs: RunsOption = None, parallel: ParallelOption = None, only: OnlyOption = None,
       agent: AgentOption = None, token_env: TokenOption = None, tried: TriedOption = 1,
       to_json: CompareJson = None) -> None:
    """Run the cases on two versions side by side and compare them. Ends with 0 when `b` should replace `a`, else 1."""
    with _problems_told():
        if a == b:
            raise ConfigError("both sides are the same", fix="name another with --a or --b")
        found = asyncio.run(_run(_suite(cases, only, agent), [a, b], load_project(project), path=project, runs=runs,
                                 parallel=parallel, token_env=token_env, keep=True))
    raise typer.Exit(_beside(found[a], found[b], (a, b), tried, to_json))


@evals.command("compare")
def compare_kept(a: Annotated[Path, typer.Argument(help="the folder of earlier results")],
                 b: Annotated[Path, typer.Argument(help="the folder of later ones")],
                 tried: TriedOption = 1, to_json: CompareJson = None) -> None:
    """Compare two kept results, case by case. Ends with 0 when `b` should replace `a`, else 1."""
    with _problems_told():
        before, after = Results.load(a), Results.load(b)
    raise typer.Exit(_beside(before, after, (a.name, b.name), tried, to_json))


@evals.command("check")
def check_cases(cases: CasesArgument, project: ProjectOption = None) -> None:
    """Read the cases, find out what is true for each, and say what is wrong with them. No agent is asked."""
    with _problems_told():
        suite = Suite.load(cases)
        problems = asyncio.run(problems_of(suite, _keystone(load_project(project))))
    held_out = sum(c.split_of(suite.held_out) == "held_out" for c in suite.cases)
    typer.echo(f"{len(suite.cases)} cases, {held_out} of them held out")
    raise typer.Exit(report(problems))


def _labels(project: Project, file: Path | None) -> Path:
    named = project.section("evals").labels
    if file is None and named is None:
        raise ConfigError("there is no file of labels", fix="name one, or set evals.labels")
    return file or project.root / str(named)


@evals.command("label")
def label(results: Annotated[list[Path], typer.Argument(help="folders of kept results")], project: ProjectOption = None,
          file: Annotated[Path | None, typer.Option("--to", help="the file (default: evals.labels)")] = None) -> None:
    """Collect answers a model judged, for people to grade: write `met: true` or `met: false` under each."""
    with _problems_told():
        out = _labels(load_project(project), file)
        known = Labels.load(out).labels if out.is_file() else []
        new = to_label((Results.load(r) for r in results), known)
    data: dict[str, Any] = {"labels": [one.model_dump(mode="json", fallback=repr) for one in [*known, *new]]}
    _write(out, yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110))
    typer.echo(f"{len(new)} answers added to {out}")


@evals.command("collect")
def collect(file: Annotated[Path, typer.Argument(help="the file of cases they are written to")],
            project: ProjectOption = None,
            server: Annotated[str | None, typer.Option("--from", help="a running server's address (default: the "
                                                                      "project's own `storage:`)")] = None,
            token_env: TokenOption = None,
            workspace: Annotated[str, typer.Option(help="whose answers, from the project's storage")] = "default",
            most: Annotated[int, typer.Option(min=1, help="answers looked at, the newest first")] = 100,
            sent_back: Annotated[bool, typer.Option("--sent-back", help="also answers of which a check refused a "
                                                                        "draft")] = False) -> None:
    """Make cases of the answers that people or judges found wrong. What a right answer holds is for you to write."""
    with _problems_told():
        found = asyncio.run(_server(server, token_env).faults(most, sent_back=sent_back) if server else
                            _faults(project, workspace, most, sent_back=sent_back))
        new = to_draft(found, ids_in(file))
        if new:
            _write(file, with_drafts(file, new))
    typer.echo(counted(found) or "no answer was found wrong")
    typer.echo(f"{len(new)} cases added to {file}" + (": say in each what to `expect`, then `keystone eval check`"
                                                      if new else ""))


async def _faults(project: Path | None, workspace: str, most: int, *, sent_back: bool) -> list[Fault]:
    ks = Keystone.from_project(load_project(project))
    try:
        if ks.storage is None:
            raise ConfigError("the answers are in the server's own memory", fix="ask the server: --from <address>")
        if (observed := observe(ks)) is None or observed.answers is None:
            raise ConfigError("the project keeps no answers", fix="switch on `observability.feedback`")
        reader = Principal(user_id="keystone", workspace=workspace)
        return [Fault.model_validate(one) for one in
                await observed.answers.reviews(reader, most, sent_back=sent_back)]
    finally:
        await ks.close()


@evals.command("calibrate")
def calibrate_judge(labels: Annotated[Path | None, typer.Argument(help="the file (default: evals.labels)")] = None,
                    project: ProjectOption = None, parallel: ParallelOption = None) -> None:
    """Let the judge grade answers that people graded, and say how far it can be trusted. Reports of runs tell it from
    then on, until the judge is another."""
    with _problems_told():
        base = load_project(project)
        config, judge = base.section("evals"), Evaluation.of(_keystone(base)).judge
        assert judge is not None  # `of` always makes one
        found = asyncio.run(calibrate(judge, Labels.load(_labels(base, labels)).labels,
                                      parallel=parallel or config.parallel))
        remember(base.root / config.results, found)
    typer.echo(agreed(found))
