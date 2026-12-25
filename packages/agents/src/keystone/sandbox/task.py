"""`data_task`: work no other tool covers, done by code a model writes and runs in a sandbox. The answer is held (`t1`)
like any other result; code, not the model, says whether it is verified (G9)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.core.display import figure
from keystone.core.errors import KeystoneError, require_extra
from keystone.core.holding import hold, refused, view_of
from keystone.core.reconcile import gaps, same
from keystone.core.references import BRACED, Resolved, field_path, resolve, rests_on, unresolved_reason
from keystone.core.results import ListInfo, Result
from keystone.core.run import RunContext, current
from keystone.core.state import SPENT_UP
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.units import KINDS, is_number, normalize_unit
from keystone.core.views import SMALL_ROWS
from keystone.models import ModelProvider, ModelQueue, calls_for
from keystone.sandbox.boxes import ChatSandbox
from keystone.sandbox.brief import brief
from keystone.sandbox.config import FILES, ROLE, SandboxConfig
from keystone.sandbox.contract import WORKING, Contract
from keystone.sandbox.data import AgentData, input_from
from keystone.sandbox.kept import KeptFiles
from keystone.sandbox.owner import project_id
from keystone.sandbox.pool import Sandboxes, SandboxState
from keystone.sandbox.session import Input, Session
from keystone.verify.typed import DEFAULT_CONSTANTS, Quoted, allowed_numbers

if TYPE_CHECKING:
    from keystone.sandbox.coder import Outcome

_UNITS = f"each with its unit: {', '.join(KINDS)}; with detail as in money:EUR or quantity:km"
Question = Annotated[str, Field(description="what to work out and by which rules, with no goal the person didn't ask "
                                            "for: each one takes time. A figure already held that it needs is cited "
                                            "in it: `rotas that meet {t1.wishes_met} wishes`")]
Inputs = Annotated[dict[str, str] | None, Field(description='the held lists it works on, each under a plain name: '
                                                            '{"visits": "{p1.rows}"}')]
Figures = Annotated[dict[str, str] | None, Field(description=f"the single values that must come back, {_UNITS}. "
                                                             'Example: {"total_cost": "money:EUR", "shifts": "count"}')]
Rows = Annotated[dict[str, str] | None, Field(description="the columns of the one table that must come back, named and "
                                                          'given a unit in the same way: {"name": "text", "hours": '
                                                          '"quantity:h"}')]
Equal = Annotated[dict[str, str] | None, Field(description=(
    "leave it out, unless a figure asked for must come out the same as one already held, counted over the same rows: "
    'that one, by the figure\'s name: {"total_cost": "{p1.total}"}. Code compares them; the task isn\'t told'))]
_NAME = re.compile(r"(?!fetched_)[A-Za-z_][A-Za-z0-9_]{0,59}")


class DataTasks:
    """Runs data tasks for one project: at most `max_running` sandboxes at once, shared fairly between people."""

    def __init__(self, config: SandboxConfig | None = None, models: ModelProvider | None = None,
                 queue: ModelQueue | None = None, root: Path | None = None) -> None:
        self.config = config or SandboxConfig()
        self.models = models
        self.queue = queue
        folder = root or Path.cwd()
        self.sandboxes = Sandboxes(self.config, project_id(folder))
        self.chats = ChatSandbox(
            self.sandboxes.chat, end=self.sandboxes.end_chat, failed=self.sandboxes.chat_failed,
            seconds=self.config.profile(FILES).timeout_s, most=sum(place.most for place in self.sandboxes.places),
            kept=KeptFiles(folder / self.config.dir, self.config.keep_mb) if self.config.keep_files else None)
        """The sandboxes agents keep their files in, one for each chat."""

    def open(self) -> None:
        """Start what is to stand `ready` before the first task comes."""
        if self.config.ready:
            self.sandboxes.open()

    async def close(self) -> None:
        """End every sandbox there is. What comes after starts new ones."""
        await asyncio.to_thread(self.chats.close)
        await asyncio.to_thread(self.sandboxes.close)

    def state(self) -> SandboxState:
        """How many sandboxes stand ready, run, were moved or left out: for a page of yours, or for what measures it."""
        return self.sandboxes.state()

    async def run(self, ctx: RunContext, question: str, inputs: dict[str, Input], contract: Contract,
                  allowed: set[float], data: AgentData | None = None) -> tuple[Outcome, Session]:
        """Do one task; returns how it ended and the session, which knows what the code read."""
        require_extra("smolagents", "sandbox")
        from keystone.sandbox.coder import Coder

        profile, config = self.config.profile(ROLE), self.config.data_task
        if self.models is None:
            raise KeystoneError("no model is set up to write the code")
        spec = ctx.service("spec")
        name = config.model or getattr(spec, "model", None)
        model, calls = self.models.get(name), calls_for(self.models, name, self.queue, queued=ctx.features.model_queue)

        async with self.sandboxes.lease(ctx.principal.hashed_id()) as lease, asyncio.timeout(profile.timeout_s):
            session = Session(lease.harness, inputs, config, lease.another, seconds=profile.timeout_s, fetch=data,
                              show_rows=int(ctx.service("small_list_rows", SMALL_ROWS)), tell=ctx.emit)
            await session.start()
            coder = Coder(session, contract, model, allowed=allowed, ask=lambda call: calls.ask(call, ctx),
                          seconds=profile.timeout_s, stopped=lambda: ctx.stop.asked or ctx.service(SPENT_UP, bool)(),
                          tell=ctx.emit)
            outcome = await coder.run(brief(question, str(ctx.service("question") or ""), inputs, contract,
                                            data.listing() if data is not None else ""))
        return outcome, session


def _units(asked: dict[str, str] | None) -> dict[str, str]:
    known = {name: normalize_unit(unit) for name, unit in (asked or {}).items()}
    wrong = [f"{name}: {(asked or {})[name]}" for name, unit in known.items() if unit is None]
    if wrong:
        raise KeystoneError(f"not a unit: {', '.join(wrong)}",
                            fix=f"give {_UNITS}")
    return {name: unit for name, unit in known.items() if unit is not None}


def _contract(figures: dict[str, str] | None, rows: dict[str, str] | None) -> Contract:
    contract = Contract(figures=_units(figures), rows=_units(rows))
    if not contract.figures and not contract.rows:
        raise KeystoneError("the task says nothing about the answer it needs",
                            fix="give figures ({name: unit}), rows ({column: unit}), or both")
    if bad := [n for n in contract.figures if n in ("rows", *WORKING) or not _NAME.fullmatch(n)]:
        raise KeystoneError(f"'{bad[0]}' can't be the name of a figure", fix="use a plain name such as total_km")
    return contract


def _inputs(asked: dict[str, str], ctx: RunContext) -> dict[str, Input]:
    if bad := [n for n in asked if not _NAME.fullmatch(n)]:
        raise KeystoneError(f"'{bad[0]}' can't be the name of an input", fix="use a plain name such as visits")
    return {name: input_from(ref, ctx) for name, ref in asked.items()}


def _cited(question: str, ctx: RunContext) -> tuple[str, list[Resolved]]:
    """The question with each held figure it cites written out, and those figures: the code may type them."""
    held: list[Resolved] = []

    def written(match: re.Match[str]) -> str:
        found = resolve(match.group(1), ctx.results)
        if found is None or not found.is_figure:
            return match.group(0)
        held.append(found)
        return str(found.value)

    return BRACED.sub(written, question), held


def _expected(asked: dict[str, str], contract: Contract, ctx: RunContext) -> dict[str, Resolved]:
    """The held figures that figures of the answer must equal."""
    expected = {}
    for name, ref in asked.items():
        if name not in contract.figures:
            raise KeystoneError(f"must_equal names '{name}', which is not in figures")
        found = resolve(ref, ctx.results)
        if found is None:
            raise KeystoneError(unresolved_reason(ref, ctx.results))
        if not is_number(found.value):
            raise KeystoneError(f"{{{found.ref}}} is no figure to compare '{name}' with")
        expected[name] = found
    return expected


def _against(worked_out: float, held: Resolved, ctx: RunContext) -> str:
    """A figure beside the held one it should equal, as the reader sees figures."""
    ours, theirs, gap = (figure(v, held.unit, ctx.display) for v in (worked_out, held.value, worked_out - held.value))
    return f"{ours}, and {held.result.source or 'an earlier step'} gives {theirs} as {field_path(held.path)}: a " \
           f"difference of {gap} that nothing explains"


def _unequal(answer: dict[str, Any], expected: dict[str, Resolved], ctx: RunContext) -> list[str]:
    pack = ctx.pack
    return [f"{name} came out as {_against(answer[name], held, ctx)}" for name, held in expected.items()
            if not same(answer[name], held.value, pack.figures if pack else None)]


def _unreconciled(used: Iterable[Input], ctx: RunContext) -> list[str]:
    """Where the lists the code read, or those they were made from, don't add up to their source's own totals."""
    pack = ctx.pack
    if pack is None:
        return []
    held = ctx.results.all()
    read: dict[str, Result] = {}
    for given in used:
        if (found := resolve(given.ref, ctx.results)) is not None:
            read |= {r.id: r for r in rests_on(found.result, ctx.results)}
    return [f"the rows of {parts.source} add up to {_against(gap.summed, gap.total, ctx)}"
            for parts in read.values() for gap in gaps(parts, held, pack, ctx.results)]


def _caveats(refs: Iterable[str], doubts: list[str], ctx: RunContext) -> list[str]:
    carried = [c for ref in refs if (found := resolve(ref, ctx.results)) for c in found.result.caveats]
    unsure = [f"Worked out by code and not verified: {'; '.join(doubts)}"] if doubts else []
    return list(dict.fromkeys([*carried, *unsure]))


def data_task_tool() -> BaseTool:
    async def data_task(question: Question, runtime: Runtime, inputs: Inputs = None, figures: Figures = None,
                        rows: Rows = None, must_equal: Equal = None, quoted_from: Quoted = None
                        ) -> tuple[str, dict[str, Any]]:
        """Have code written and run for work the other tools can't do: figures across several lists, optimisation,
        schedules, reshaping. For one filter, sum or join use the other tools: they are faster. Ask in one task for
        everything that belongs together, such as a plan and its totals. The code can read every row of your own data
        tools itself, so don't call one just to pass its list on. The answer is held: cite {tN.total_cost} or
        {tN.rows[0].hours}. `verified` true means code has checked its shape and that its figures come from the
        inputs: use it as it is, don't have it worked out again."""
        ctx = current(runtime)
        tasks: DataTasks | None = ctx.service("data_tasks")
        if tasks is None:
            return refused("Code can't be run here.")
        try:
            contract, given = _contract(figures, rows), _inputs(inputs or {}, ctx)
            expected = _expected(must_equal or {}, contract, ctx)
            asked, cited = _cited(question, ctx)
            allowed = allowed_numbers(ctx, messages_of(runtime), DEFAULT_CONSTANTS, quoted_from) \
                | {float(c.value) for c in cited if is_number(c.value)}
            data = AgentData(ctx, runtime, tasks.config.data_task.max_pages)
            if not given and not data.tools:
                raise KeystoneError("the task has no inputs",
                                    fix="name the held lists it works on: {visits: '{p1.rows}'}")
            outcome, session = await tasks.run(ctx, asked, given, contract, allowed, data)
        except TimeoutError:
            return refused(f"The data task took longer than {tasks.config.profile(ROLE).timeout_s} seconds and was "
                           "stopped. Ask for less at once.")
        except KeystoneError as exc:
            return refused(f"Can't do the data task: {exc.advice}")
        if outcome.answer is None:
            return refused(f"The data task gave no answer: {outcome.why}")
        used = [session.inputs[name] for name in sorted(session.opened)]
        shaky = [f"{{{c.ref}}}, which the task was given, is itself not verified" for c in cited
                 if c.result.verified is False]
        doubts = [*outcome.doubts, *shaky, *_unequal(outcome.answer, expected, ctx), *_unreconciled(used, ctx)]
        made = outcome.answer.get("rows")
        whole = all(given.complete for given in used)
        result = hold(ctx, outcome.answer, kind="task", source="data_task",
                      args={"question": question, "inputs": inputs or {}, **({"quoted_from": quoted_from} if quoted_from
                                                                       else {})},
                      units={**contract.figures, **{f"rows.{c}": u for c, u in contract.rows.items()}},
                      lists={"rows": ListInfo(returned=len(made), total=len(made) if whole else None,
                                              truncated=not whole)} if made is not None else {},
                      caveats=_caveats([*(given.ref for given in used), *(c.ref for c in cited)], doubts, ctx),
                      verified=not doubts, derived_from=[*(given.ref for given in used), *(c.ref for c in cited)],
                      outside=any(given.outside for given in used) or any(c.result.outside for c in cited))
        ctx.emit("results.held", result_id=result.id, kind=result.kind, source="data_task")
        return view_of(ctx, result, note="; ".join(outcome.notes))

    return own_tool(data_task, holds=True)
