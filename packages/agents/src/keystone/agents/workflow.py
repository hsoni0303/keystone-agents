"""The tool `run_phases` (`workflow:` on an orchestrator): the same work for each of many things, in phases that build
on each other. The agent says what is needed as data; code gives the pieces to the members and keeps what they hand
back in one list for each phase, which is queried, ranked and cited as any other.

- Nothing runs before all of it is checked and its pieces are counted. Above a set number the person is asked first.
- A member works on a piece as on any request: its report is checked, its figures are references to what it read.
- A piece that fails is a row that says so. The phases after it go on with those that were finished.
- A finished piece is kept for the rest of the question: the same piece asked again, after a failure or a crash, is not
  done again.
- Pieces run beside each other, so none can stop the run to ask the person."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.errors import GraphBubbleUp

from keystone.agents.frame import reserve_call_id
from keystone.agents.handover import reads
from keystone.agents.members import CallOutcome, Team, call_member
from keystone.agents.phases import (
    AT_ONCE,
    CALL,
    ITEM,
    PIECES,
    PROBLEM,
    STATUS,
    Phase,
    Phases,
    check_phases,
    figure_of,
    handing_in,
    rows_of,
    with_phases,
)
from keystone.agents.plans import NEEDS_APPROVAL, in_plan
from keystone.core.check import call_prefixes
from keystone.core.errors import KeystoneError
from keystone.core.hashing import fingerprint
from keystone.core.holding import hold, refused, view_of
from keystone.core.ids import ResultKind, register_kind
from keystone.core.question import DONT, GO_ON, agreed
from keystone.core.references import BRACED, find_all, held_for, resolve
from keystone.core.render import render
from keystone.core.results import Result, Results
from keystone.core.run import RunContext, current
from keystone.core.specdoc import spec_hash
from keystone.core.specs import AgentSpec, OrchestratorSpec
from keystone.core.state import SPENT_UP
from keystone.core.tooling import Runtime, own_tool, parse_fields
from keystone.core.units import comparable, kind_of
from keystone.core.words import phrase
from keystone.core.workflow import WorkflowSettings
from keystone.tools.rows import UNIT, Table, key_of
from keystone.verify.render import qualify_data

NAME = "run_phases"
DONE, FAILED, NOT_RUN = "done", "failed", "not_run"
CAVEATS = 8
ASKS = phrase("{title}: this takes up to {pieces} pieces of work. Go on?")
NO_FIELDS = "it ended without handing in the fields"

PHASE = register_kind(ResultKind("phase", "ph", by_model=True))
ROW = register_kind(ResultKind("item", "it"))


@dataclass
class Piece:
    """One row of a phase, as it is given to the member and as it came back."""

    row: dict[str, Any]
    need: str
    key: str
    item: Result | None = None
    """The row, held for the member where the request cites it."""
    status: str = NOT_RUN
    problem: str | None = None
    call: str | None = None
    values: dict[str, tuple[Any, str | None]] = field(default_factory=dict)
    refs: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)

    def kept(self) -> dict[str, Any]:
        return {"call": self.call, "values": {k: list(v) for k, v in self.values.items()}, "refs": self.refs,
                "caveats": self.caveats}

    def take(self, kept: dict[str, Any]) -> None:
        self.status, self.call = DONE, kept["call"]
        self.values = {k: (v[0], v[1]) for k, v in kept["values"].items()}
        self.refs, self.caveats = kept["refs"], kept["caveats"]


class PhaseTeam:
    """The team as the pieces of a phase find it: the member hands in the phase's fields. It is made for the phase
    alone, so that a team that writes many of them keeps none."""

    def __init__(self, team: Team, own: AgentSpec) -> None:
        self.team, self.own = team, own
        self._graph: Any = None

    def spec(self, name: str) -> AgentSpec:
        return self.own if name == self.own.name else self.team.spec(name)

    def compiled(self, spec: AgentSpec) -> Any:
        if spec is not self.own:
            return self.team.compiled(spec)
        self._graph = self._graph or self.team.build(spec)
        return self._graph

    def build(self, spec: AgentSpec) -> Any:
        return self.team.build(spec)


def used_up(ctx: RunContext) -> str | None:
    """Why no further piece of work begins."""
    left = ctx.time_left()
    if ctx.stop.asked:
        return "the work was stopped"
    if left is not None and left <= 0:
        return "the time was up"
    return "what the question may use was used up" if ctx.service(SPENT_UP, bool)() else None


async def call_apart(ctx: RunContext, team: Team, parent: OrchestratorSpec, member: str, need: str, call_id: str
                     ) -> CallOutcome:
    """A member's work beside that of others, which can't stop the run to ask the person."""
    full = ctx.frame.under(call_id)
    at_once: set[str] = ctx.services.setdefault(AT_ONCE, set())
    at_once.add(full)
    try:
        return await call_member(ctx, team, parent, member, need, call_id, apart=True)
    except GraphBubbleUp:
        return CallOutcome(call_id, member, "failed", error=NEEDS_APPROVAL)
    finally:
        at_once.discard(full)


@dataclass
class Work:
    """One call of the tool, under way."""

    ctx: RunContext
    team: Team
    parent: OrchestratorSpec
    asked: Phases
    held: dict[str, str] = field(default_factory=dict)
    """The result each phase has become."""
    seen: list[str] = field(default_factory=list)
    """What the agent is shown of each."""

    @property
    def pieces_kept(self) -> dict[str, dict[str, Any]]:
        kept: dict[str, dict[str, Any]] = self.ctx.services.setdefault(PIECES, {})
        return kept

    async def run(self) -> tuple[str, dict[str, Any]]:
        self.ctx.emit("workflow.started", title=self.asked.title, phases=[
            {"id": p.id, "member": p.member, "each": p.each} for p in self.asked.phases])
        try:
            for phase in self.asked.phases:
                if not await self._phase(phase):
                    left = [p.id for p in self.asked.phases[self.asked.phases.index(phase) + 1:]]
                    self.seen += [f"Not begun, as nothing came of {phase.id}: {', '.join(left)}"] if left else []
                    break
        finally:
            self.ctx.emit("workflow.ended", title=self.asked.title, results=dict(self.held))
        return "\n\n".join(self.seen), {"result_ids": list(self.held.values())}

    async def _phase(self, phase: Phase) -> bool:
        """Whether the phases after it can go on."""
        try:
            data = rows_of(phase, self.ctx.results, self.held)
        except KeystoneError as exc:
            self.seen.append(f"Phase {phase.id} could not begin: {exc}")
            return False
        own = handing_in(self.team.spec(phase.member), phase.gives)
        pieces = self._pieces(phase, data, spec_hash(own))
        self.ctx.emit("workflow.phase_started", id=phase.id, member=phase.member, pieces=len(pieces))
        reports: list[CallOutcome] = []
        try:
            await self._all(phase, pieces, PhaseTeam(self.team, own), reports)
        finally:  # also when it is stopped: what was finished is there to answer with
            if phase.gives and pieces:
                self._hold(phase, data, pieces)
            self.ctx.emit("workflow.phase_ended", id=phase.id, result=self.held.get(phase.id), **_counts(pieces))
        if not phase.gives:
            self.seen += [f"Phase {phase.id}: {r.content()}" for r in reports] or [
                f"Phase {phase.id}: not done: {pieces[0].problem}"]
        elif not pieces:
            self.seen.append(f"Phase {phase.id}: no row was left to work on ({'; '.join(data.did)})")
        return bool(pieces) and any(p.status == DONE for p in pieces)

    def _pieces(self, phase: Phase, data: Table, member: str) -> list[Piece]:
        source = held_for(self.held.get(phase.each, phase.each), self.ctx.results) if phase.each else None
        rid = self.ctx.results.new_id("item") if phase.each else ""
        need = with_phases(phase.need, self.held)
        return [self._piece(need, row, data, source, rid, member) for row in data.rows]

    def _piece(self, need: str, row: dict[str, Any], data: Table, source: Result | None, rid: str,
               member: str) -> Piece:
        """A row's text goes into the request as it stands. A figure with a unit goes as a reference, so that it can be
        cited and calculated with; so does what people outside wrote, which a model only reads fenced."""
        plain = {c: v for c, v in row.items() if not c.startswith(UNIT)}
        units = {c: u for c in plain if (u := row.get(UNIT + c, data.units.get(c)))}
        outside = source is not None and source.outside
        cited: list[str] = []

        def filled(match: Any) -> str:
            said = match.group(1).strip()
            if said.partition(".")[0] != ITEM:
                return str(match.group(0))
            column = said.partition(".")[2] or next(iter(plain))
            value = plain.get(column)
            if value is None:
                return "(not known)"
            if not outside and column not in units and not isinstance(value, dict | list):
                return key_of(value) or ""
            cited.append(f"{rid}.{column}")
            return f"{{{rid}.{column}}}"

        text = BRACED.sub(filled, need)
        behind = [found.value for ref in find_all(text) if (found := resolve(ref, self.ctx.results)) is not None]
        said = [self.ctx.frame.call_id, member, text.replace(f"{{{rid}.", "{item.") if rid else text, behind,
                [plain.get(ref.partition(".")[2]) for ref in cited]]
        key = fingerprint(said, 24)
        item = Result(id=rid, kind="item", value=plain, units=units, source=source.source,
                      measured_at=source.measured_at, meanings=source.meanings, from_outside=outside,
                      from_code=not source.is_source) if cited and source is not None else None
        return Piece(row, text, key, item)

    async def _all(self, phase: Phase, pieces: list[Piece], team: Team, reports: list[CallOutcome]) -> None:
        refs = {m.name: m for m in self.parent.member_refs()}
        beside = min(refs[phase.member].max_parallel or self.parent.max_parallel, len(pieces))
        waiting = iter(pieces)

        async def works() -> None:
            for piece in waiting:
                if phase.gives and (kept := self.pieces_kept.get(piece.key)) is not None:
                    piece.take(kept)
                elif why := used_up(self.ctx):
                    piece.problem = why
                else:
                    await self._one(phase, piece, team, reports)

        async with asyncio.TaskGroup() as group:
            for _ in range(beside):
                group.create_task(works())

    async def _one(self, phase: Phase, piece: Piece, team: Team, reports: list[CallOutcome]) -> None:
        ctx = self.ctx
        piece.call = reserve_call_id(ctx, call_prefixes(self.parent)[phase.member])
        need = piece.need
        if piece.item is not None:
            need += self._given(piece.item, ctx.results.child(piece.call), need)
        outcome = await call_apart(ctx, team, self.parent, phase.member, need, piece.call)
        reports.append(outcome)
        self._read(phase, piece, outcome)
        if piece.status == DONE and phase.gives:
            self.pieces_kept[piece.key] = piece.kept()
            if ctx.keeper is not None:
                await ctx.keeper.save()

    def _given(self, item: Result, child: Results, need: str) -> str:
        """Hold the row for the member, and how each reference to it reads."""
        child.put(item)
        found = [resolve(ref, child) for ref in dict.fromkeys(find_all(need)) if ref.partition(".")[0] == item.id]
        return "\n\nHeld for you, to cite and calculate with as it stands:\n" + "\n".join(
            f"- {{{f.ref}}}: {reads(f, self.ctx)}" for f in found if f is not None)

    def _read(self, phase: Phase, piece: Piece, outcome: CallOutcome) -> None:
        """What a piece handed back, as the values of its row."""
        report = outcome.final.get("object") or {}
        if outcome.status != "done":
            piece.status = FAILED
            piece.problem = outcome.error or f"it says this is for {report.get('to')}: {report.get('reason')}"
            return
        names = [g.name for g in phase.gives]
        if names and not any(n in report for n in names):
            piece.status, piece.problem = FAILED, NO_FIELDS
            return
        piece.status = DONE
        flags = list(outcome.final.get("flags") or [])
        for give in phase.gives:
            value = qualify_data(report.get(give.name), outcome.call_id)
            if isinstance(value, str) and give.kind == "figure":
                found = figure_of(value, self.ctx.results, self.ctx.display)
                if not isinstance(found, str) and not comparable(found[1], give.unit or found[1]):
                    found = f"it is in {found[1]}, not in {give.unit}"
                if isinstance(found, str):
                    flags.append(f"{give.name}: {found}")
                    continue
                piece.refs += find_all(value)
                plain = give.unit is not None and kind_of(found[1]) == "number"
                piece.values[give.name] = (found[0], give.unit if plain else found[1])
            elif isinstance(value, str):
                piece.refs += find_all(value)
                piece.values[give.name] = (render(value, self.ctx.results, self.ctx.display).text, None)
            else:
                piece.values[give.name] = (value, None)
        if flags and names:  # it went out marked: no phase builds on it as if it had passed
            piece.status, piece.problem = FAILED, "not fully checked: " + "; ".join(map(str, flags))
        piece.caveats = [f"{outcome.call_id}: {c}" for c in qualify_data(report.get("caveats"), outcome.call_id) or []]

    def _hold(self, phase: Phase, data: Table, pieces: list[Piece]) -> None:
        """The phase's list: what was in each row, what its piece handed back, and how it went."""
        data.rows = [p.row for p in pieces]
        for give in phase.gives:
            data.add(give.name, [p.values.get(give.name, (None, None)) for p in pieces], None, give.what)
        for name, told in ((CALL, [p.call for p in pieces]), (STATUS, [p.status for p in pieces]),
                           (PROBLEM, [p.problem for p in pieces])):
            if name != PROBLEM or any(told):
                data.add(name, [(value, None) for value in told], None, name)
        rows, units = data.held()
        caveats = [c for p in pieces for c in p.caveats]
        more = [f"and {len(caveats) - CAVEATS} more of the members' caveats"] if len(caveats) > CAVEATS else []
        each = self.held.get(phase.each or "")
        listed = f"{{{each}.rows}}" if each else phase.each
        result = hold(self.ctx, {"rows": rows}, kind="phase", source=NAME, units=units, lists={"rows": data.info},
                      args={"title": self.asked.title, "phase": phase.id, "member": phase.member,
                            "need": with_phases(phase.need, self.held), "each": listed},
                      caveats=[*data.caveats, *caveats[:CAVEATS], *more],
                      derived_from=[*([listed] if listed else []), *(ref for p in pieces for ref in p.refs)])
        self.held[phase.id] = result.id
        self.ctx.emit("results.held", result_id=result.id, kind=result.kind, source=NAME)
        counts = _counts(pieces)
        note = f"phase {phase.id}: {counts['done']} of {counts['pieces']} pieces done"
        if counts["failed"] or counts["not_run"]:
            why = next(p.problem for p in pieces if p.problem)
            note += (f"; {counts['failed']} failed, {counts['not_run']} not run, such as: {why}. Ask for the same "
                     "again to do only those")
        self.seen.append(view_of(self.ctx, result, note)[0])


def _counts(pieces: list[Piece]) -> dict[str, int]:
    said = [p.status for p in pieces]
    return {"pieces": len(said), "done": said.count(DONE), "failed": said.count(FAILED),
            "not_run": said.count(NOT_RUN)}


def _too_many(ctx: RunContext, rules: WorkflowSettings, asked: Phases, most: dict[str, int]) -> str | None:
    """Why this many pieces are not begun; the person is asked about more than `ask_above`."""
    total, before = sum(most.values()), len(ctx.service(PIECES, {}))
    each = ", ".join(f"{phase} {n}" for phase, n in most.items())
    if total + before > rules.pieces:
        return (f"Not begun: it may take {total} pieces ({each}), and a question may take {rules.pieces}"
                + (f", of which {before} are done" if before else "") + ". Work on fewer rows (`where`), or say in the "
                "answer what is left out.")
    if rules.ask_above is None or total <= rules.ask_above:
        return None
    if ctx.alone or in_plan(ctx):
        return (f"Not begun: it may take {total} pieces ({each}), and nobody is there to agree to more than "
                f"{rules.ask_above}. Work on fewer rows (`where`), and say what is left out.")
    yes, said = agreed(ctx, ctx.display.say(ASKS, title=asked.title, pieces=total), GO_ON, DONT,
                       about={"pieces": dict(most)})
    return None if yes else f"Not begun: the person was asked about {total} pieces and said: {said}"


def phases_tool(parent: OrchestratorSpec, team: Team, rules: WorkflowSettings) -> BaseTool:
    async def run_phases(runtime: Runtime, **fields: Any) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        asked = parse_fields(Phases, fields)
        if isinstance(asked, str):
            return refused(asked)
        found = check_phases(asked, {m.name: team.spec(m.name) for m in parent.member_refs()}, ctx.results)
        if found.problems:
            return refused("Not begun, nothing was run:\n" + "\n".join(f"- {p}" for p in found.problems))
        if why := _too_many(ctx, rules, asked, found.most):
            return refused(why)
        return await Work(ctx, team, parent, asked).run()

    return own_tool(run_phases, schema=Phases, holds=True, description=(
        "The same work for each of many things, such as every row of a list: say once what is needed, in one or more "
        "phases, and code gives each row to the member and puts what they hand back in one list, which you query, rank "
        "and cite. A later phase works on what an earlier one found: check it with another member, or look further "
        "only where it matters (`where`). Every phase is checked and counted before anything runs. For one or a few "
        "different requests use delegate."))
