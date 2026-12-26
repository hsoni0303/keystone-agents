"""Work in phases, as an agent writes it down: for each phase the member that does it, what is needed, the list it is
done for, and the fields each piece hands back. Code checks all of it, and counts the pieces, before anything runs."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    create_model,
    field_validator,
    model_validator,
)

from keystone.core.display import Display
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED, Resolved, bare, find_all, ref_to, resolve, strings, unresolved_reason
from keystone.core.results import Result, Results
from keystone.core.specs import AgentSpec, OrchestratorSpec, WorkerSpec
from keystone.core.strict import Strict
from keystone.core.units import comparable, measure, normalize_unit
from keystone.tools.rows import UNIT, Table, Where, columns_of
from keystone.verify.held import walk
from keystone.verify.numbers import count_numbers, in_digits, written_numbers
from keystone.verify.protocols import CheckContext, Issue, check
from keystone.verify.schemas import Answer, Handed, NotShown, Report, schema_of

PIECES = "_pieces"
"""The service with what each finished piece handed back."""
AT_ONCE = "_pieces_at_work"
"""The service with the calls that are at work as pieces, side by side."""
STOPPABLE = "_stoppable"
"""The service with the task of each call that the person can stop by itself."""
ITEM = "item"
LABEL = 80
CALL, STATUS, PROBLEM = "call", "status", "problem"
ADDED = (CALL, STATUS, PROBLEM)
"""The columns code adds to a phase's rows."""


class Give(Strict):
    """One field that every piece hands back: a column of the phase's list."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", description="lower-case letters, digits and _")
    what: str = Field(description="what stands in it")
    kind: Literal["text", "figure", "yes_no"] = Field("text", description=(
        "figure: a number with its source, to rank, add up and compare later"))
    options: list[str] | None = Field(None, description="with kind text: the only words it may be")
    unit: str | None = Field(None, description=(
        "with kind figure: the one unit of the column, where the source may not say it: a currency's code, percent, "
        "days, quantity:min"))

    @model_validator(mode="after")
    def _one_kind(self) -> Give:
        if self.options is not None and (self.kind != "text" or not self.options):
            raise ValueError(f"{self.name}: `options` go with kind text, and name at least one")
        if self.unit is not None:
            if self.kind != "figure":
                raise ValueError(f"{self.name}: a `unit` goes with kind figure")
            self.unit = normalize_unit(self.unit)
            if self.unit is None:
                raise ValueError(f"{self.name}: no such unit: write a currency's code, percent, days, quantity:min")
        return self


class Phase(Strict):
    id: str = Field(pattern=r"^[a-z][a-z_]*$", description="a short name, letters and _ only")
    member: str
    need: str = Field(description="What one piece needs, whole in itself. {item.<column>} is filled in from its row")
    each: str | None = Field(None, description=(
        "One piece for each row of this list: a held one ({p1.rows}), or the id of an earlier phase, for the rows it "
        "finished. Left out: the phase is one piece"))
    items: list[str] = Field(default_factory=list, description=(
        "Instead of `each`: things the person named themselves, word for word, one piece for each: {item.name}"))
    where: list[Where] = Field(default_factory=list, description="Only the rows of `each` that match")
    gives: list[Give] = Field(default_factory=list, description="What each piece hands back; needed with `each`")

    @field_validator("each")
    @classmethod
    def _bare(cls, value: str | None) -> str | None:
        return bare(value) or None if value else None

    @model_validator(mode="after")
    def _rows_of_a_list(self) -> Phase:
        if self.items and self.each is not None:
            raise ValueError(f"{self.id}: name the list in `each` or its things in `items`, not both")
        if self.where and self.each is None:
            raise ValueError(f"{self.id}: `where` picks rows of `each`: name the list")
        return self

    def braced(self) -> list[str]:
        return [said.strip() for said in BRACED.findall(self.need)]


class Phases(Strict):
    title: str = Field(description="What the whole is for, in a few words")
    phases: list[Phase] = Field(min_length=1, description="In order: each may build on those before it")

    @model_validator(mode="after")
    def _by_id(self) -> Phases:
        """An earlier phase's rows may be named as they are cited, too: `{find.rows}` for `find`."""
        ids = {f"{p.id}.rows": p.id for p in self.phases}
        for phase in self.phases:
            phase.each = ids.get(phase.each or "", phase.each)
        return self


def rows_of(phase: Phase, results: Results, held: dict[str, str]) -> Table:
    """The rows a phase works on, one a piece. `held`: the result of each phase that has run."""
    if phase.each is None:
        return Table(Resolved("", [{}], None, Result(id="", value=[{}]), []))
    before = held.get(phase.each)
    ref = f"{before}.rows" if before else phase.each
    found = resolve(ref, results)
    if found is None or not found.is_list:
        raise KeystoneError(f"{{{ref}}} is no list" if found else unresolved_reason(ref, results),
                            fix="name a held list, such as {p1.rows}, or an earlier phase")
    data = Table(found)
    if before:
        data.where([Where(column=STATUS, value="done")], results)
        for row in data.rows:
            for column in ADDED:
                row.pop(column, None)
    given = [w.model_copy(update={"value": with_phases(w.value, held)}) for w in phase.where]
    data.where(given, results)
    return data


def label_of(row: dict[str, Any]) -> str:
    """What a person knows a piece by: the first thing its row says."""
    said = next((str(v) for c, v in row.items() if not c.startswith(UNIT) and isinstance(v, str | int)), "")
    return said if len(said) <= LABEL else said[:LABEL - 1] + "…"


def with_phases(value: Any, held: dict[str, str]) -> Any:
    """`{find.rows}` as the result the phase `find` has become."""
    if isinstance(value, list):
        return [with_phases(v, held) for v in value]
    return BRACED.sub(lambda m: "{" + _renamed(m.group(1).strip(), held) + "}", value) \
        if isinstance(value, str) else value


def _head(said: str) -> str:
    return re.split(r"[.\[]", said, maxsplit=1)[0]


def _renamed(said: str, held: dict[str, str]) -> str:
    head = _head(said)
    return held[head] + said[len(head):] if head in held else said


def _names_a_phase(value: Any, phases: set[str]) -> bool:
    given = value if isinstance(value, list) else [value]
    return any(_head(said.strip()) in phases for v in given if isinstance(v, str) for said in BRACED.findall(v))


class Checked(Strict):
    """What is wrong with the phases, and how many pieces each takes at most."""

    problems: list[str] = Field(default_factory=list)
    most: dict[str, int] = Field(default_factory=dict)


def check_phases(asked: Phases, members: dict[str, AgentSpec], results: Results) -> Checked:
    out = Checked()
    columns: dict[str, list[str]] = {}
    for phase in asked.phases:
        for problem in _problems(phase, members, results, columns, out.most):
            out.problems.append(f"{phase.id}: {problem}")
        columns.setdefault(phase.id, [])
        out.most.setdefault(phase.id, 1)
    return out


def _problems(phase: Phase, members: dict[str, AgentSpec], results: Results, columns: dict[str, list[str]],
              most: dict[str, int]) -> Iterator[str]:
    """What is wrong with one phase; notes its columns and its pieces for the phases after it."""
    if phase.id in columns or phase.id == ITEM:
        yield "this id is taken: give each phase its own"
    spec = members.get(phase.member)
    if spec is None:
        yield f"'{phase.member}' is not a member (members: {', '.join(members)})"
    elif phase.gives and spec.ending is None:
        yield f"'{phase.member}' can't hand back fields: only an agent of this project can"
    elif phase.gives and spec.ending is not None and (taken := [g.name for g in phase.gives
                                                                if g.name in _base(spec).model_fields]):
        yield f"a report has a field '{taken[0]}' already: call yours something else"
    if phase.each is not None and not phase.gives:
        yield "say in `gives` what each piece hands back"
    known: list[str] = []
    if phase.each in columns:
        known, most[phase.id] = [c for c in columns[phase.each] if c not in ADDED], most[phase.each]
        if not columns[phase.each]:
            yield f"the phase '{phase.each}' hands back no fields: give it `gives`"
        yield from (f"there is no column '{w.column}' in '{phase.each}': it has {', '.join(known)}"
                    for w in phase.where if known and w.column not in known)
    elif phase.each is not None:
        later = [w for w in phase.where if _names_a_phase(w.value, set(columns))]
        try:
            data = rows_of(phase.model_copy(update={"where": [w for w in phase.where if w not in later]}), results, {})
            known, most[phase.id] = columns_of(data.rows), len(data.rows)
            data.check(w.column for w in later)
            if not data.rows:
                yield "no row is left to work on: " + ("; ".join(data.did) or "the list is empty")
        except KeystoneError as exc:
            yield str(exc)
    names = [g.name for g in phase.gives]
    yield from (f"the column '{n}' is there twice, or already in the list: call yours something else"
                for n in dict.fromkeys(names) if names.count(n) > 1 or n in (*known, *ADDED))
    yield from _unfilled(phase, known, results, columns)
    if phase.gives:
        columns[phase.id] = [*known, *names, *ADDED]


def _unfilled(phase: Phase, known: Sequence[str], results: Results, columns: dict[str, list[str]]) -> Iterator[str]:
    """What stands in braces in `need` and names nothing."""
    for said in dict.fromkeys(phase.braced()):
        head, column = _head(said), said.partition(".")[2]
        if head == ITEM:
            if phase.each is None:
                yield f"{{{said}}}: there is no item without `each`"
            elif known and (column not in known if column else len(known) > 1):
                yield f"{{{said}}}: an item has {', '.join(f'{{item.{c}}}' for c in known)}"
        elif head in columns:
            if not columns[head]:
                yield f"{{{said}}}: the phase '{head}' hands back no fields: give it `gives`"
        elif resolve(said, results) is None:
            yield unresolved_reason(said, results)
    if phase.each is not None and known and ITEM not in map(_head, phase.braced()):
        yield "`need` says nothing of the item, so every piece would be the same: name a column, such as " \
              f"{{item.{known[0]}}}"


# --- what a piece hands back ---


def _base(spec: AgentSpec) -> type[BaseModel]:
    own = schema_of(spec.ending) if spec.ending is not None and not spec.ends_in_text else None
    return own or (Answer if isinstance(spec, OrchestratorSpec) else Report)


_NONE = frozenset({"", "null", "none", "n/a", "na", "-", "—"})
_AS_STATED = ("the number as what you read says it, code finds it there: 35; or the reference in braces of a figure "
              "you hold; null when there is none")


def _none_said(value: Any) -> Any:
    """null, also where a model writes a word for it."""
    return None if isinstance(value, str) and bare(value).lower() in _NONE else value


def _stated(value: str) -> str:
    if not find_all(value) and not any(c.isdigit() for c in value):
        raise ValueError(_AS_STATED)
    return value


Stated = Annotated[str, AfterValidator(_stated), NotShown()]
"""A figure by reference, or as a text states it with the reference to the text."""


@dataclass(frozen=True)
class HandedFigure:
    """Marks a figure among a phase's fields, with the unit it is asked for in."""

    unit: str | None


_TYPES: dict[str, Any] = {"text": str, "figure": Stated, "yes_no": bool}
_UNIT_WORD = re.compile(r"\s?([A-Za-z]+)\b")
UNKNOWN = "null when it is not known or there is none"


def _amounts(text: str, unit: str | None, display: Display) -> Iterator[tuple[set[float], float, str | None, bool]]:
    """The numbers a text states: how each may be written, its value in `unit`, its own unit where none is asked,
    and whether it is written in the kind of `unit`."""
    asked = measure(unit)
    for one in in_digits(text, frozenset(), display):
        word = _UNIT_WORD.match(text, one.end)
        own = measure(word[1]) if word else None
        if one.value is None or (asked and own and asked[0] != own[0]):
            continue
        if asked and own:
            value = round(one.value * own[1] / asked[1], 9)
            yield {one.value, value}, value, None, True
        else:
            yield {one.value}, one.value, f"quantity:{word[1]}" if word and own and unit is None else None, False
            if own and own[1] != 1 and unit is None:
                yield {one.value * own[1]}, one.value * own[1], f"quantity:{own[0]}", False


def _read_by(call: str, results: Results) -> dict[str, str]:
    """Every text that a call has read, or that was read here, by its reference."""
    held, before = (results.child(call), f"{call}.") if call else (results, "")
    return {before + ref_to(r.id, path): node for r in held.all() if r.outside
            for path, node in walk(r.value, []) if isinstance(node, str)}


def figure_of(said: str, results: Results, display: Display, unit: str | None = None, call: str = ""
              ) -> tuple[Any, str | None, str | None] | str:
    """The value, unit and reference of a figure that a piece hands back, or what is wrong with it. A model finds the
    number in what it read and then slips on how to cite or convert it. So code looks for it in the text it names, or
    in those that `call` has read, and gives it in `unit`. A 0 that stands nowhere says that there is none."""
    refs, own = find_all(said), BRACED.sub(" ", said)
    typed = written_numbers(own, display) if count_numbers(own, display) == 1 else set()
    found = next((f for ref in refs if (f := resolve(ref, results)) is not None), None)
    if found is not None and found.is_figure and (not typed or found.value in typed):
        return (found.value, found.unit, found.ref) if comparable(found.unit, unit or found.unit) \
            else f"it is in {found.unit}, not in {unit}"
    texts = {found.ref: "\n".join(strings(found.value))} if found is not None else _read_by(call, results)
    there = {(value, its, ref) for ref, text in texts.items()
             for ways, value, its, of_unit in _amounts(text, unit, display) if (ways & typed if typed else of_unit)}
    if len({(value, its) for value, its, _ in there}) == 1:
        return min(there)
    if typed == {0}:
        return None, None, None
    if found is None:
        return unresolved_reason(refs[0], results) if refs else f"nothing it read says {said!r}"
    if typed and (same := typed & written_numbers(texts[found.ref], display)):  # as words say it
        return max(same), None, found.ref
    return f"{{{found.ref}}} doesn't say {said!r}" if typed else f"{{{found.ref}}} is no figure"


@lru_cache(maxsize=256)
def _schema(base: type[BaseModel], gives: str) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for one in map(Give.model_validate, json.loads(gives)):
        kind: Any = Literal[tuple(one.options)] if one.options else _TYPES[one.kind]
        if "none" not in map(str.lower, one.options or ()):
            kind = Annotated[kind | None, BeforeValidator(_none_said)]
        if one.kind == "figure":
            kind = Annotated[kind, HandedFigure(one.unit)]
        how = _AS_STATED if one.kind == "figure" else UNKNOWN
        fields[one.name] = (kind, Field(description=f"{one.what}; {how}"))
    # the name says what is in it: two agents that differ in their fields only are two agents
    made: type[BaseModel] = create_model(f"{base.__name__}_{hashlib.sha256(gives.encode()).hexdigest()[:12]}",
                                         __base__=base, **fields)
    return made


@check("handed")
def _handed(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """The figures of a phase's fields stand in what the piece read. It hears so while it can still correct them."""
    figures = [(name, mark.unit) for name, field in type(obj).model_fields.items() for mark in field.metadata
               if isinstance(mark, HandedFigure)]
    return [Issue("handed", name, f"{found}: {_AS_STATED}") for name, unit in figures
            if isinstance(said := getattr(obj, name), str)
            and isinstance(found := figure_of(said, ctx.results, ctx.display, unit), str)]


def handing_in(spec: AgentSpec, gives: Sequence[Give], alone: bool = False) -> AgentSpec:
    """The member as it works in a phase: what it hands in has the phase's fields too. `alone`: only they are read,
    so our own report is left out with its findings and claims; a report of the project's own stays whole."""
    if not gives or spec.ending is None:
        return spec
    base = Handed if alone and _base(spec) is Report else _base(spec)
    schema = _schema(base, json.dumps([g.model_dump() for g in gives], sort_keys=True))
    where = "report" if isinstance(spec, WorkerSpec) else "answer"
    checks = {"handed": "send_back", **spec.ending.checks}
    return spec.model_copy(update={where: spec.ending.model_copy(update={"schema_": schema, "checks": checks})})


def hands_in_fields(spec: AgentSpec) -> bool:
    """It works in a phase and hands in its fields, with no report around them."""
    return isinstance(spec, WorkerSpec) and issubclass(_base(spec), Handed)
