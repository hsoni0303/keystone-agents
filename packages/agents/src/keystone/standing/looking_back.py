"""A look back whether a request worked. Its kind says what to read, how to compare it and after how many days
(`outcome` in requests.yaml). Code reads that as the one who asked, when they send it and when it is carried out, and
again when the days are over; then it says better, same or worse, with the figures then and now. No model has a part."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

from pydantic import BaseModel, Field

from keystone.core.display import figure
from keystone.core.errors import KeystoneError, Location, Problem, told
from keystone.core.principal import Principal
from keystone.core.references import Resolved, is_whole, unit_of
from keystone.core.requests import Colleague, LineOutcome, Outcome, OutcomeRule, Request, Verdict
from keystone.core.results import InMemoryResultStore
from keystone.core.units import is_number
from keystone.standing.comparing import differs
from keystone.standing.reading import read_now
from keystone.standing.recipes import Recipe, Step, Tools, reads_data, team_tools
from keystone.storage import Due
from keystone.timetable import Next, Timetable

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.standing")
LOOK_BACK = "requests.look_back"
"""What the timetable calls it."""
AGAIN = timedelta(hours=1)
THEN_WITHIN = timedelta(days=1)
"""A figure read later than this after a step is not how things were at that step."""
NOW_WITHIN = timedelta(days=7)
"""How long it is tried to look back when nothing can be read."""
SECONDS = 200.0
"""How long the reading may take, for all lines."""
SIGNED_OUT = "the one who asked is signed out"


class Read(BaseModel):
    """A figure as it was, or why there is none."""

    value: float | None = None
    unit: str | None = None
    shown: str = ""
    at: datetime
    why: str = ""


class Kept(BaseModel):
    then: dict[str, Read] = Field(default_factory=dict)
    """How things were, by what was read (`Wanted.key`)."""
    step_at: datetime | None = None
    """The step at which things are still to be read."""
    look_at: datetime | None = None
    """When to look back; None: it is not carried out yet."""


class Wanted(NamedTuple):
    """What is read for one line of a request, or for all of it."""

    what: str
    args: dict[str, Any]
    row: dict[str, Any]

    @property
    def call(self) -> str:
        return json.dumps(self.args, sort_keys=True, default=str)

    @property
    def key(self) -> str:
        return json.dumps([self.args, self.row], sort_keys=True, default=str, ensure_ascii=False)


def wanted_for(request: Request, rule: OutcomeRule) -> list[Wanted]:
    lines: Sequence[Any] = [line.values for line in request.included()]
    if not lines or not rule.names() & {name for values in lines for name in values}:
        lines = [{}]
    found = []
    for values in lines:
        said = {**request.fields, **values}
        args = {k: said[v[1:-1]].value if rule.is_field(v) else v for k, v in rule.args.items()}
        about = [said[name].shown for name in rule.names() if name in values]
        found.append(Wanted(", ".join(sorted(about)) or request.title, args,
                            {column: said[name].value for column, name in rule.match.items()}))
    return found


class LookBack:
    def __init__(self, keystone: Keystone) -> None:
        self.keystone = keystone
        self.timetable: Timetable = keystone.service("timetable", Timetable)
        self.timetable.on(LOOK_BACK, self._look)
        keystone.requests.on_step.append(self._step)
        keystone.services["look_back"] = self

    def _rule(self, request: Request) -> OutcomeRule | None:
        kind = self.keystone.requests.kinds.get(request.kind)
        return kind.outcome if kind is not None and self.keystone.features.requests else None

    async def _step(self, request: Request, person: Principal) -> None:
        """A person did something with a request: what is read of it, and when, follows from that."""
        action = request.steps[-1].action
        if (rule := self._rule(request)) is None or action == "approve":
            return
        now, owner = self.timetable.now(), _as_person(request.owner, request)

        def next_(there: Due | None) -> tuple[datetime | None, dict[str, Any]] | None:
            if action == "send":
                return now, Kept(step_at=now).model_dump(mode="json")
            if action != "record" or there is None:
                return None
            kept = Kept.model_validate(there.data)
            if kept.look_at is not None:  # what was written down is only put right
                return there.at, there.data
            return now, kept.model_copy(update={"step_at": now, "look_at": now + timedelta(days=rule.after_days)}
                                        ).model_dump(mode="json")

        try:
            here = person.hashed_id() == owner.hashed_id()
            await self.timetable.plan(person if here else owner, LOOK_BACK, next_, about=request.id, known=here)
        except Exception:
            log.exception("a look back at request %s could not be planned", request.id)

    async def _look(self, due: Due) -> Next:
        kept, now = Kept.model_validate(due.data), self.timetable.now()
        request = await self.keystone.requests.held(due.id.rpartition("/")[2])
        if request is None or (rule := self._rule(request)) is None:
            return lambda _: None
        back = kept.look_at is not None and now >= kept.look_at
        if not back and (kept.step_at is None or now >= kept.step_at + THEN_WITHIN):
            return _later(kept, {}, None)
        found, failed = await self._read(due, wanted_for(request, rule), rule)
        if back and kept.look_at is not None:
            if failed and now < kept.look_at + NOW_WITHIN:
                return _later(kept, {}, now + AGAIN)
            await self._say(request, rule, kept.then, found)
            return lambda _: None
        read = {key: one for key, one in found.items() if one.value is not None or key not in kept.then}
        return _later(kept, read, now + AGAIN if failed else None)

    async def _read(self, due: Due, wanted: Sequence[Wanted], rule: OutcomeRule) -> tuple[dict[str, Read], bool]:
        """Each figure as it is now, and whether something could not be read that may be had later."""
        now = self.timetable.now()
        person, signed_in = await self.timetable.known(due)
        if not signed_in:
            return {w.key: Read(at=now, why=SIGNED_OUT) for w in wanted}, True
        await self.keystone.prepare()
        tools = tools_with(self.keystone, rule.tool)
        lists: dict[str, Resolved | str] = {}
        try:
            async with asyncio.timeout(SECONDS):
                for w in wanted:
                    if w.call not in lists:
                        lists[w.call] = await self._call(person, w.args, rule, tools)
        except TimeoutError:
            log.warning("%s took too long for a look back", rule.tool)
        got = [(w, lists.get(w.call, "it took too long")) for w in wanted]
        return {w.key: Read(at=now, why=held) if isinstance(held, str) else self._figure(held, w, rule, now)
                for w, held in got}, any(isinstance(held, str) for _, held in got)

    async def _call(self, person: Principal, args: dict[str, Any], rule: OutcomeRule, tools: Tools) -> Resolved | str:
        """What the tool gives, or why it gives nothing."""
        if rule.tool in tools and not reads_data(tools[rule.tool][0]):
            return f"{rule.tool} does more than read data"
        recipe = Recipe(steps=[Step(id=InMemoryResultStore().new_id("tool"), tool=rule.tool, args=args)],
                        path=list((rule.rows or rule.figure).split(".")), what=rule.label)
        try:
            return await read_now(self.keystone, person, recipe, tools, self.timetable.now())
        except TimeoutError:
            raise
        except Exception as exc:
            log.warning("%s could not be read for a look back", rule.tool, exc_info=exc)
            return told(exc)[1]

    def _figure(self, got: Resolved, wanted: Wanted, rule: OutcomeRule, now: datetime) -> Read:
        value, unit = got.value, got.unit
        if rule.rows is not None:
            rows = value if isinstance(value, list) else []
            there = [i for i, r in enumerate(rows) if isinstance(r, dict)
                     and all(_same(r.get(column), wanted_) for column, wanted_ in wanted.row.items())]
            if len(there) > 1:
                return Read(at=now, why="it stands in the list more than once")
            if not there and (rule.absent is None or not is_whole(got)):
                return Read(at=now, why="it is not in the list")
            unit = unit_of(got.result, [*got.path, there[0] if there else 0, rule.figure])
            value = rows[there[0]].get(rule.figure) if there else rule.absent
        if not is_number(value):
            return Read(at=now, why="there is no figure")
        return Read(value=float(value), unit=unit, shown=figure(value, unit, self.keystone.display), at=now)

    async def _say(self, request: Request, rule: OutcomeRule, then: Mapping[str, Read], now: Mapping[str, Read]
                   ) -> None:
        """Write it on the request, and tell the one who asked and the one who decided."""
        lines = [_compared(w.what, then.get(w.key), now[w.key], rule) for w in wanted_for(request, rule)]
        outcome = Outcome(label=rule.label, days=rule.after_days, lines=lines, at=self.timetable.now(),
                          verdict=_overall([line.verdict for line in lines]))
        await self.keystone.requests.looked_back(request.id, outcome)
        if not (notices := self.keystone.services.get("notices")):
            return
        people = {c.user_id: c for c in (request.owner, request.decided_by) if c is not None}
        for colleague in people.values():
            await notices.tell(_as_person(colleague, request), "request", "outcome", request.id, request.title,
                               text=outcome.words(self.keystone.display), at=outcome.at)


def _later(kept: Kept, read: Mapping[str, Read], again: datetime | None) -> Next:
    """Go on with what is kept, and with what was read. A step that came meanwhile has its own time."""

    def next_(there: Due | None) -> tuple[datetime | None, dict[str, Any]] | None:
        if there is None:
            return None
        current = Kept.model_validate(there.data)
        same = current.step_at == kept.step_at
        after = current.model_copy(update={"then": current.then | dict(read)} | (
            {"step_at": None} if same and again is None else {}))
        at = min(filter(None, (again, after.look_at)), default=None) if same else there.at
        return at, after.model_dump(mode="json")

    return next_


def _same(there: Any, wanted: Any) -> bool:
    return bool(there == wanted) or (there is not None and str(there).strip() == str(wanted).strip())


def _compared(what: str, then: Read | None, now: Read, rule: OutcomeRule) -> LineOutcome:
    said = LineOutcome(what=what, then=then.shown if then else "", then_at=then.at if then else None,
                       now=now.shown, now_at=now.at, verdict="unread")
    if then is None or then.value is None:
        return said.model_copy(update={"why": f"then: {then.why if then else 'nothing was read'}"})
    if now.value is None:
        return said.model_copy(update={"why": f"now: {now.why}"})
    if then.unit != now.unit:
        return said.model_copy(update={"why": "it is in another unit now"})
    if not differs(then.value, now.value, rule.moved_by):
        return said.model_copy(update={"verdict": "same"})
    better = (now.value < then.value) == (rule.better == "lower")
    return said.model_copy(update={"verdict": "better" if better else "worse"})


def _overall(verdicts: Sequence[Verdict]) -> Verdict:
    """One word for all lines. What could not be read is never part of a success."""
    said = set(verdicts)
    if {"better", "worse"} <= said:
        return "mixed"
    worst_first: tuple[Verdict, ...] = ("worse", "unread", "better")
    return next((v for v in worst_first if v in said), "same")


def _as_person(colleague: Colleague, request: Request) -> Principal:
    return Principal(user_id=colleague.user_id, name=colleague.name, workspace=request.workspace)


def tools_with(keystone: Keystone, name: str) -> Tools:
    """The tools of a team that has this one."""
    teams = (team_tools(keystone.builder, agent) for agent in keystone.agents)
    return next((tools for tools in teams if name in tools), {})


def look_back_problems(keystone: Keystone) -> list[Problem]:
    """Kinds of request whose outcome code could not read."""
    if not keystone.features.requests:
        return []
    found = []
    for name, kind in keystone.requests.kinds.items():
        if kind.outcome is None:
            continue
        tool = kind.outcome.tool
        try:
            tools = tools_with(keystone, tool)
        except KeystoneError:  # an agent that can't be built: said elsewhere
            return []
        if tool in tools and not reads_data(tools[tool][0]):
            found.append(_problem(f"{name}.outcome: {tool} does more than read data, and code calls it by itself",
                                  "name a tool that only reads"))
        elif tool not in tools and not any(getattr(a, "mcp", None) for a in keystone.agents.values()):
            found.append(_problem(f"{name}.outcome: no agent has the tool {tool}", "name a data tool of an agent"))
    return found


def _problem(message: str, fix: str) -> Problem:
    return Problem(code="requests.outcome", message=f"requests.yaml: {message}", fix=fix,
                   location=Location(path="requests.yaml"))
