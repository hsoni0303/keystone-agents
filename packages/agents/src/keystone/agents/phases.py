"""Work in phases, as an agent writes it down: for each phase the member that does it, what is needed, the list it is
done for, and the fields each piece hands back. Code checks all of it, and counts the pieces, before anything runs."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Sequence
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
from keystone.core.references import BRACED, Resolved, bare, find_all, resolve, strings, unresolved_reason
from keystone.core.results import Result, Results
from keystone.core.specs import AgentSpec, OrchestratorSpec, WorkerSpec
from keystone.core.strict import Strict
from keystone.core.units import normalize_unit
from keystone.tools.rows import Table, Where, columns_of
from keystone.verify.numbers import count_numbers, written_numbers
from keystone.verify.schemas import Answer, NotShown, Report, schema_of

PIECES = "_pieces"
"""The service with what each finished piece handed back."""
AT_ONCE = "_pieces_at_work"
"""The service with the calls that are at work as pieces, side by side."""
ITEM = "item"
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
    where: list[Where] = Field(default_factory=list, description="Only the rows of `each` that match")
    gives: list[Give] = Field(default_factory=list, description="What each piece hands back; needed with `each`")

    @field_validator("each")
    @classmethod
    def _bare(cls, value: str | None) -> str | None:
        return bare(value) or None if value else None

    @model_validator(mode="after")
    def _rows_of_a_list(self) -> Phase:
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
_AS_STATED = ("write it as a reference, {p1.total}; one that only stands in a text as it stands there, with the text "
              "behind it: 35 ({p1.text}); null when there is none")


def _none_said(value: Any) -> Any:
    """null, also where a model writes a word for it."""
    return None if isinstance(value, str) and bare(value).lower() in _NONE else value


def _stated(value: str) -> str:
    if not find_all(value):
        raise ValueError(_AS_STATED)
    return value


Stated = Annotated[str, AfterValidator(_stated), NotShown()]
"""A figure by reference, or as a text states it with the reference to the text."""
_TYPES: dict[str, Any] = {"text": str, "figure": Stated, "yes_no": bool}
UNKNOWN = "null when it is not known or there is none"


def figure_of(said: str, results: Results, display: Display) -> tuple[Any, str | None] | str:
    """The value and unit a piece hands back for a figure, or what is wrong with it."""
    ref = find_all(said)[0]
    found = resolve(ref, results)
    if found is None:
        return unresolved_reason(ref, results)
    own = BRACED.sub(" ", said)
    if not (typed := count_numbers(own, display)):
        return f"{{{ref}}} is no figure" if isinstance(found.value, list | dict) or not found.is_figure \
            else (found.value, found.unit)
    there = {n for text in strings(found.value) for n in written_numbers(text, display)}
    stated = written_numbers(own, display) & there
    return (max(stated), None) if typed == 1 and stated else f"{{{ref}}} doesn't say {said!r}"


@lru_cache(maxsize=256)
def _schema(base: type[BaseModel], gives: str) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for one in map(Give.model_validate, json.loads(gives)):
        kind: Any = Literal[tuple(one.options)] if one.options else _TYPES[one.kind]
        if "none" not in map(str.lower, one.options or ()):
            kind = Annotated[kind | None, BeforeValidator(_none_said)]
        how = _AS_STATED if one.kind == "figure" else UNKNOWN
        fields[one.name] = (kind, Field(description=f"{one.what}; {how}"))
    # the name says what is in it: two agents that differ in their fields only are two agents
    made: type[BaseModel] = create_model(f"{base.__name__}_{hashlib.sha256(gives.encode()).hexdigest()[:12]}",
                                         __base__=base, **fields)
    return made


def handing_in(spec: AgentSpec, gives: Sequence[Give]) -> AgentSpec:
    """The member as it works in a phase: what it hands in has the phase's fields too."""
    if not gives or spec.ending is None:
        return spec
    schema = _schema(_base(spec), json.dumps([g.model_dump() for g in gives], sort_keys=True))
    where = "report" if isinstance(spec, WorkerSpec) else "answer"
    return spec.model_copy(update={where: spec.ending.model_copy(update={"schema_": schema})})
