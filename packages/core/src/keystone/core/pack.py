"""Packs: a folder that brings a domain. Only `pack.yaml` is required; a missing optional file switches off the
features that need it, with the reason recorded."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from keystone.core import yamlio
from keystone.core.display import Display
from keystone.core.errors import ConfigError, Location, Problem
from keystone.core.plugins import ImplSpec, build_impl
from keystone.core.requests.kinds import RequestKinds
from keystone.core.said import PackWords
from keystone.core.standing.schedule import Schedule
from keystone.core.strict import Strict
from keystone.core.units import is_known
from keystone.core.weekdays import WEEKDAYS, WEEKEND, Weekday


class PackManifest(Strict):
    name: str
    version: str = "0.1.0"
    keystone: str | None = None
    description: str = ""
    entry: list[str] = Field(default_factory=list)


class Term(Strict):
    term: str
    means: str
    also: list[str] = Field(default_factory=list)
    misread: str | None = None
    two_meanings: bool = False


class Glossary(Strict):
    terms: list[Term] = Field(default_factory=list)


class FieldInfo(Strict):
    meaning: str | None = None
    unit: str | None = None
    nulls: str | None = None


class ListDecl(Strict):
    row: str | None = None
    key: str | None = None


class Identity(Strict):
    """A reconciliation identity: `sum` of a list's column equals another figure. `when`: which argument of its
    tool (left) has to be the same as which of the other tool (right)."""

    sum: str
    equals: str
    when: dict[str, str] = Field(default_factory=dict)


class Window(Strict):
    """The period some figures of a tool cover: from its own dates, or in words. Each name is a field of the result, or
    else an argument of the call."""

    fields: list[str] = Field(default_factory=list)
    """The fields it is about, such as `rows.revenue`; none for all of them."""
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None
    over: str | None = None
    """The period in words, where there are no dates: "the last 30 days", or "{period}" for what a field says."""
    data_from: str | None = None
    """Where the first day with data stands, when the source may start later than the period asked for."""
    when: dict[str, Any] = Field(default_factory=dict)
    """The arguments of the call it holds for."""

    @model_validator(mode="after")
    def _says_when(self) -> Window:
        if not (self.from_ or self.to or self.over):
            raise ValueError("a period needs `from` and `to`, or `over`")
        return self


class ToolEntry(Strict):
    purpose: str | None = None
    fields: dict[str, FieldInfo] = Field(default_factory=dict)
    lists: dict[str, ListDecl] = Field(default_factory=dict)
    reconciles: list[Identity] = Field(default_factory=list)
    period: list[Window] = Field(default_factory=list)
    subject: list[str] = Field(default_factory=list)
    """The arguments that say which thing or which period the figures are about. The others say how it is counted: an
    answer says so when one of those differs from what an earlier answer gave."""


def with_empty(meaning: str | None, empty: str | None) -> str:
    """What a field means, and what it says when it is empty."""
    return "; ".join([*([meaning] if meaning else []), *([f"empty: {empty}"] if empty else [])])


class Dictionary(Strict):
    tools: dict[str, ToolEntry] = Field(default_factory=dict)

    def units_for(self, tool: str) -> dict[str, str]:
        entry = self.tools.get(tool)
        return {name: f.unit for name, f in entry.fields.items() if f.unit} if entry else {}

    def meanings_for(self, tool: str) -> dict[str, str]:
        entry = self.tools.get(tool)
        return {name: said for name, f in entry.fields.items() if (said := with_empty(f.meaning, f.nulls))} \
            if entry else {}


class Calendar(Strict):
    fiscal_year_start_month: int = Field(default=1, ge=1, le=12)
    fiscal_year_named_by: Literal["end", "start"] = "end"
    """The calendar year a fiscal year over two of them is named by: `end`: April 2025 to March 2026 is FY2026."""
    week_start: Weekday = "monday"
    weekend: tuple[Weekday, ...] = WEEKEND
    """The days nobody works: a schedule for workdays passes over them. Empty: every day is a working day."""
    closed: tuple[date, ...] | ImplSpec = ()
    """Other days on which nobody works, holidays: the days, or `{impl: pkg.mod:make}` where `make()` gives
    `(date) -> bool`. A schedule for workdays passes over them too."""
    timezone: str = "UTC"

    @cached_property
    def _asks_closed(self) -> Callable[[date], bool]:
        return build_impl(self.closed) if isinstance(self.closed, ImplSpec) else frozenset(self.closed).__contains__

    def is_closed(self, day: date) -> bool:
        return bool(self._asks_closed(day))

    def next(self, every: Schedule, after: datetime) -> datetime:
        """When a schedule is due after a moment, on these working days."""
        return every.next(after, self.weekend, self.is_closed)

    @field_validator("weekend")
    @classmethod
    def _some_day_is_worked(cls, days: tuple[Weekday, ...]) -> tuple[Weekday, ...]:
        if set(days) >= set(WEEKDAYS):
            raise ValueError("that is every day of the week, and one has to be a working day")
        return days


class ColumnLabel(Strict):
    label: str | None = None
    values: dict[str, str] = Field(default_factory=dict)
    signed: bool = False
    """A gain or a loss: a chart's bars show it with its sign, in the colour of either."""
    explain: bool = False
    """Not known to every reader: a workbook's first sheet says what it means."""


class Labels(Strict):
    agents: dict[str, str] = Field(default_factory=dict)
    columns: dict[str, ColumnLabel] = Field(default_factory=dict)


class ColumnRule(Strict):
    type: Literal["text", "number", "date", "code"] | None = None
    """`code` is text that looks like a number: it is never added up."""
    null_means: str | None = None
    sentinel_dates: list[str] = Field(default_factory=list)
    names: str | None = None
    """The master list its codes are named by: a query's rows then carry the name beside each code."""


class DataRules(Strict):
    masters: dict[str, dict[str, str]] = Field(default_factory=dict)
    columns: dict[str, ColumnRule] = Field(default_factory=dict)

    def prepare(self, value: Any) -> tuple[Any, dict[str, str], dict[str, str]]:
        """Data as its columns' rules read it: a placeholder date becomes empty. Also the unit each rule gives a field,
        and what an empty one means, by the field's path."""
        units: dict[str, str] = {}
        empty: dict[str, str] = {}

        def walk(node: Any, path: str) -> Any:
            if isinstance(node, list):
                return [walk(item, path) for item in node]
            if not isinstance(node, dict):
                return node
            out = {}
            for key, inside in node.items():
                field, rule = f"{path}.{key}".removeprefix("."), self.columns.get(str(key))
                if rule is None or isinstance(inside, dict | list):
                    out[key] = walk(inside, field)
                    continue
                if rule.type:
                    units[field] = "text" if rule.type == "code" else rule.type
                if rule.null_means:
                    empty[field] = rule.null_means
                out[key] = None if str(inside)[:10] in rule.sentinel_dates else inside
            return out

        return walk(value, "") if self.columns else value, units, empty

    def named(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Rows with the name of each code beside it (`store`, then `store_name`): a list grouped by a code still says
        what each row is. A column of another name counts when each of its values is a code of one such list."""
        lists = {rule.names: self.masters.get(rule.names, {}) for rule in self.columns.values() if rule.names}
        added: dict[str, dict[str, str]] = {}
        for column in dict.fromkeys(k for row in rows for k in row) if lists else ():
            held = {str(v).strip() for row in rows if (v := row.get(column)) not in (None, "")}
            if (rule := self.columns.get(column)) is not None:
                fits = [lists[rule.names]] if rule.names else []
            else:
                fits = [names for names in lists.values() if held <= set(names)]
            if len(fits) == 1 and held & set(fits[0]) and not _says(rows, column, fits[0]):
                added[column] = fits[0]
        return [{k: v for key, value in row.items() for k, v in (
            (key, value), *([(f"{key}_name", added[key].get(str(value).strip()))] if key in added else []))}
                for row in rows] if added else rows


def _says(rows: list[dict[str, Any]], column: str, names: dict[str, str]) -> bool:
    """Whether the rows already carry the names of `column`'s codes."""
    return any(f"{column}_name" == other or all(row.get(other) == names.get(str(row.get(column)).strip())
                                                for row in rows) for other in rows[0])


class FigureRules(Strict):
    """Numbers that may be typed in text without a reference (G2 exceptions), and how close equal figures are."""

    constants: list[str] = Field(default_factory=list)
    spelled_also: list[str] = Field(default_factory=list)
    tolerance_relative: float = Field(default=0, ge=0)
    tolerance_absolute: float = Field(default=0, ge=0)
    """How far apart two figures that should be equal may be, beyond the precision the source gives them to."""


# Optional files: the features each turns on, and the model validating it.
FILES: dict[str, tuple[str, type[BaseModel]]] = {
    "glossary.yaml": ("glossary (define, glossary injection)", Glossary),
    "dictionary.yaml": ("data dictionary (units, meanings, find_measure, reconciliation)", Dictionary),
    "display.yaml": ("display rules", Display),
    "calendar.yaml": ("fiscal calendar (period)", Calendar),
    "labels.yaml": ("labels", Labels),
    "data_rules.yaml": ("data rules (masters, resolve, labels)", DataRules),
    "figures.yaml": ("figure rules (typed-figure exceptions, tolerance)", FigureRules),
    "requests.yaml": ("kinds of request (draft_request)", RequestKinds),
    "words.yaml": ("what is heard in other languages than English", PackWords),
}


class Pack(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    manifest: PackManifest
    root: Path
    definitions: dict[str, str] = Field(default_factory=dict)
    glossary: Glossary = Field(default_factory=Glossary)
    dictionary: Dictionary = Field(default_factory=Dictionary)
    display: Display = Field(default_factory=Display)
    calendar: Calendar = Field(default_factory=Calendar)
    labels: Labels = Field(default_factory=Labels)
    data_rules: DataRules = Field(default_factory=DataRules)
    figures: FigureRules = Field(default_factory=FigureRules)
    requests: RequestKinds = Field(default_factory=RequestKinds)
    words: PackWords = Field(default_factory=PackWords)
    prompts: dict[str, str] = Field(default_factory=dict)
    skills: list[Path] = Field(default_factory=list)
    off: dict[str, str] = Field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.manifest.name


def calendar_of(pack: Pack | None) -> Calendar:
    """The pack's calendar; the usual one without a pack."""
    return pack.calendar if pack is not None else Calendar()


def split_definitions(text: str) -> dict[str, str]:
    """Markdown sections by `##` heading."""
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in text.splitlines():
        if m := re.match(r"^##\s+(.+?)\s*$", line):
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current, lines = m.group(1), []
        elif current is not None:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    return sections


def _validation_problems(exc: ValidationError, lines: yamlio.LineMap) -> list[Problem]:
    return [Problem(code="pack.invalid", message=e["msg"], location=lines.locate(tuple(e["loc"])),
                    fix="see the pack file reference") for e in exc.errors()]


def _load_yaml_files(root: Path, fields: dict[str, Any], problems: list[Problem]) -> dict[str, str]:
    """Validate each optional YAML file into `fields`; returns the features off and why."""
    problems += [Problem(code="pack.unread_file", message=f"nothing reads {path.name}", fix=f"a pack's files are: "
                         f"pack.yaml, {', '.join(FILES)}", location=Location(file=str(path)))
                 for path in sorted(root.glob("*.y*ml")) if path.name not in {"pack.yaml", *FILES}]
    off: dict[str, str] = {}
    for file, (feature, model) in FILES.items():
        target = root / file
        if not target.is_file():
            off[feature] = f"no {file}"
            continue
        data, lines = yamlio.load(target)
        try:
            fields[file.removesuffix(".yaml")] = model.model_validate(data or {})
        except ValidationError as exc:
            problems += _validation_problems(exc, lines)
    return off


def _load_folders(root: Path) -> dict[str, Any]:
    """Definitions, prompts and skills."""
    fields: dict[str, Any] = {}
    if (definitions := root / "definitions.md").is_file():
        fields["definitions"] = split_definitions(definitions.read_text(encoding="utf-8"))
    if (prompts := root / "prompts").is_dir():
        fields["prompts"] = {p.stem: p.read_text(encoding="utf-8") for p in sorted(prompts.glob("*.md"))}
    if (skills := root / "skills").is_dir():
        fields["skills"] = sorted(p.parent for p in skills.glob("*/SKILL.md"))
    return fields


def load_pack(path: str | Path) -> Pack:
    """Load and validate one pack folder; every problem is reported at once."""
    root = Path(path).resolve()
    manifest_file = root / "pack.yaml"
    if not manifest_file.is_file():
        raise ConfigError(f"{root} is not a pack: pack.yaml is missing", location=Location(file=str(manifest_file)),
                          fix="create pack.yaml with at least `name:`")
    problems: list[Problem] = []
    data, lines = yamlio.load(manifest_file)
    fields: dict[str, Any] = {"root": root}
    try:
        fields["manifest"] = PackManifest.model_validate(data or {})
    except ValidationError as exc:
        problems += _validation_problems(exc, lines)
    fields["off"] = _load_yaml_files(root, fields, problems)
    fields.update(_load_folders(root))
    pack = Pack.model_validate(fields) if not problems else None
    if pack is not None:
        problems += cross_check(pack)
    if any(p.severity == "error" for p in problems) or pack is None:
        raise ConfigError(f"pack at {root} has {len(problems)} problem(s)", problems=problems)
    return pack


def cross_check(pack: Pack) -> list[Problem]:
    """Checks across a pack's files."""
    problems = []
    for tool, entry in pack.dictionary.tools.items():
        for name, info in entry.fields.items():
            if info.unit and not is_known(info.unit):
                problems.append(Problem(
                    code="pack.unknown_unit", message=f"dictionary.yaml: {tool}.{name} has unknown unit '{info.unit}'",
                    fix="use money, count, percent, ratio, days, quantity, date, datetime, text or number",
                    location=Location(file=str(pack.root / "dictionary.yaml"))))
    rules = pack.data_rules
    for column, rule in rules.columns.items():
        if rule.names and rule.names not in rules.masters:
            problems.append(Problem(
                code="pack.unknown_master", message=f"data_rules.yaml: {column} is named by '{rule.names}', "
                "which is no master list", fix=f"use one of: {', '.join(sorted(rules.masters)) or 'none is defined'}",
                location=Location(file=str(pack.root / "data_rules.yaml"))))
    return [*problems, *_request_problems(pack)]


def _request_problems(pack: Pack) -> list[Problem]:
    where, found = Location(file=str(pack.root / "requests.yaml")), []
    for name, kind in pack.requests.kinds.items():
        both = sorted(set(kind.fields) & set(kind.lines))
        if both:
            found.append(Problem(code="pack.request_field_twice", location=where, fix="give one of them another name",
                                 message=f"requests.yaml: {name} has '{both[0]}' in its fields and in its lines"))
        missing = sorted(kind.outcome.names() - set(kind.fields) - set(kind.lines)) if kind.outcome else []
        if missing:
            found.append(Problem(code="pack.request_outcome", location=where, fix="name one of its fields",
                                 message=f"requests.yaml: {name}.outcome needs '{missing[0]}', and has no such field"))
        for field, rules in (*kind.fields.items(), *kind.lines.items()):
            if rules.unit and not is_known(rules.unit):
                found.append(Problem(code="pack.unknown_unit", location=where, fix="use a unit: count, money:EUR",
                                     message=f"requests.yaml: {name}.{field} has unknown unit '{rules.unit}'"))
            if rules.names and rules.names not in pack.data_rules.masters:
                found.append(Problem(
                    code="pack.unknown_master", location=where, message=f"requests.yaml: {name}.{field} is named by "
                    f"'{rules.names}', which is no master list of data_rules.yaml",
                    fix=f"use one of: {', '.join(sorted(pack.data_rules.masters)) or 'none is defined'}"))
    return found


def merge_packs(packs: list[Pack]) -> Pack | None:
    """Several packs as one: later packs override earlier ones by key."""
    if not packs:
        return None
    merged = packs[0].model_copy(deep=True)
    for pack in packs[1:]:
        merged.definitions.update(pack.definitions)
        merged.glossary = Glossary(terms=[*merged.glossary.terms, *pack.glossary.terms])
        merged.dictionary = Dictionary(tools={**merged.dictionary.tools, **pack.dictionary.tools})
        merged.requests = RequestKinds(kinds={**merged.requests.kinds, **pack.requests.kinds})
        merged.prompts.update(pack.prompts)
        merged.skills = [*merged.skills, *pack.skills]
        for name in ("display", "calendar", "labels", "data_rules", "figures"):
            if (pack.root / f"{name}.yaml").is_file():
                setattr(merged, name, getattr(pack, name))
        merged.off = {k: v for k, v in merged.off.items() if k in pack.off}
    return merged
