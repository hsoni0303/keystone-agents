"""`draft_request`: an agent drafts a request of one of the pack's kinds, from held results. It goes nowhere: the
person reads it, sends it, and somebody else approves it (G10, G11). Every value is copied by code."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from langchain_core.tools import BaseTool
from pydantic import Field, create_model

from keystone.core.addresses import GivenAddresses, safe_text
from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence
from keystone.core.holding import hold, refused, view_of
from keystone.core.references import BRACED, REFERENCE, find_all, find_result, resolve, strings, unresolved_reason
from keystone.core.render import render
from keystone.core.requests import Content, Line, Reading, Request, RequestError, RequestField, RequestKind, Value
from keystone.core.requests import Source as DataSource
from keystone.core.requests.rules import WORDS, drafted, redraft
from keystone.core.results import Result
from keystone.core.run import RunContext, current
from keystone.core.sources import origins, outside_sources
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.tools.masters import masters_of
from keystone.tools.rows import UNIT, Table, table
from keystone.verify.leaving import settled
from keystone.verify.numbers import written_numbers
from keystone.verify.schemas import column_keys
from keystone.verify.typed import Quoted, allowed_numbers

NAME = "draft_request"
REQUEST_TOOLS = frozenset({NAME})
"""Tools the `requests` feature switch takes away."""
ROWS_TOLD = 5
"""Rows that are wrong in one draft, told one by one."""
OF_CHAT = "requests_of_chat"
"""The service with the chat's requests as they stood when the question came."""


class RequestBook(Protocol):
    """Where drafts go (`keystone.agents.requests.Requests`)."""

    async def draft(self, request: Request) -> Request: ...

    async def redraft(self, id: str, rule: Callable[[Request], Request]) -> Request: ...


def held_requests(ctx: RunContext) -> list[Result]:
    return ctx.results.all("request")


def drafted_requests(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the person's question when requests were drafted in the chat (a context provider)."""
    now: Mapping[str, Request] = {r.id: r for r in ctx.service(OF_CHAT, ())}
    names = {str(r.args.get("request")): r.id for r in held_requests(ctx)}
    said = []
    for id_, name in names.items():
        if (request := now.get(id_)) is None:
            continue
        by = f" by {request.decided_by}" if request.decided_by and request.status in ("approved", "sent_back") else ""
        said.append(f"- {name}: '{request.title}', {WORDS[request.status]}{by}")
        if note := request.sent_back_with():
            said.append(fence(note, f"the note of {request.decided_by}", "request"))
    return ("Requests drafted in this chat, as they stand now (draft_request with `revises` changes one that is still "
            "with the person):\n" + "\n".join(said)) if said else None


@dataclass
class Drafting:
    """One call of the tool, being read. Everything wrong with it is said at once."""

    ctx: RunContext
    kind: RequestKind
    name: str
    typed: set[float]
    """The figures this call may type: the person's own."""
    reading: Reading
    cites: list[str]
    """What any of its texts cites."""
    problems: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    """What it was made from."""
    caveats: list[str] = field(default_factory=list)

    def _try(self, read: Callable[[], Value]) -> Value | None:
        try:
            return read()
        except KeystoneError as exc:
            self.problems.append(exc.in_a_list)
            return None

    def words(self, what: str, text: str) -> str:
        """A text with its references filled in."""
        text, wrong = settled(text, self.ctx, self.typed, self.cites)
        self.problems += [problem.replace(" is typed", f" is typed in the {what}", 1) for problem in wrong]
        for ref in BRACED.findall(text):
            found = resolve(ref, self.ctx.results)
            if found is None:
                self.problems.append(unresolved_reason(ref, self.ctx.results))
            elif isinstance(found.value, list | dict):
                self.problems.append(f"{{{ref}}} is a list or a group: name one figure in it")
            self.refs.append(ref)
        shown = render(text, self.ctx.results, self.ctx.display).text
        return safe_text(shown, GivenAddresses(self.ctx))[0].strip()

    def given(self, name: str, rules: RequestField, raw: Any) -> Value | None:
        """A value the call writes: a reference to a held one, or the person's own."""
        text = str(raw).strip()
        if rules.type == "number" and not REFERENCE.fullmatch(text) and \
                written_numbers(text, self.ctx.display) - self.typed:
            _, wrong = settled(text, self.ctx, self.typed, link=False)
            self.problems += [f"{name}: {problem}" for problem in wrong or ["cite one held figure, and nothing else"]]
            return None
        whole = REFERENCE.fullmatch(text)
        if whole is None:
            if rules.type == "text":
                return self._try(lambda: self.reading.value(name, rules, self.words(name, text)))
            return self._try(lambda: self.reading.value(name, rules, raw))
        ref = whole.group(1)
        found = resolve(ref, self.ctx.results)
        if found is None:
            self.problems.append(unresolved_reason(ref, self.ctx.results))
            return None
        self.refs.append(ref)
        return self._try(lambda: self.reading.value(name, rules, found.value, unit=found.unit, ref=ref))

    def fields(self, given: Mapping[str, Any]) -> dict[str, Value]:
        """The values of the request itself."""
        unknown = [n for n in given if n not in self.kind.fields and n not in self.kind.lines]
        if unknown:
            known = ", ".join([*self.kind.fields, *self.kind.lines]) or "none"
            self.problems.append(f"a {self.name} has no field {', '.join(unknown)}; its fields are: {known}")
        missing = [n for n, rules in self.kind.fields.items() if rules.required and given.get(n) in (None, "")]
        if missing:
            self.problems.append(f"it needs in `fields`: {', '.join(missing)}")
        return {n: value for n, rules in self.kind.fields.items()
                if given.get(n) not in (None, "") and (value := self.given(n, rules, given[n])) is not None}

    def lines(self, source: str | None, columns: Mapping[str, str], given: Mapping[str, Any], *, cut_is_fine: bool
              ) -> list[Line]:
        """Its list: a line for each row of a held one, or a single line written in `fields`."""
        same = {n: given[n] for n in self.kind.lines if n in given and given[n] not in (None, "")}
        constant = {n: value for n, raw in same.items() if (value := self.given(n, self.kind.lines[n], raw))}
        if not self.kind.lines:
            if source:
                self.problems.append(f"a {self.name} has no list: leave `lines` out")
            return []
        if not source:
            missing = [n for n, rules in self.kind.lines.items() if rules.required and n not in same]
            if missing:
                self.problems.append("name in `lines` the held list whose rows are its lines; for a single line, give "
                                     f"in `fields` also {', '.join(missing)}")
            return [Line(id="l1", values=constant)] if constant else []
        try:
            data = table(source, self.ctx.results)
        except KeystoneError as exc:
            self.problems.append(exc.advice)
            return []
        self.refs.append(data.source)
        self._whole(data, cut_is_fine=cut_is_fine)
        found = self._columns(data, columns, [n for n in self.kind.lines if n not in same])
        lines, before = [], len(self.problems)
        for i, row in enumerate(data.rows[:self.kind.max_lines]):
            values = dict(constant)
            for name, column in found.items():
                unit = row.get(UNIT + column, data.units.get(column))
                value = self._try(lambda n=name, c=column, u=unit, at=row, i=i: self.reading.value(  # type: ignore[misc]
                    n, self.kind.lines[n], at.get(c), unit=u, ref=f"{data.source}[{i}].{c}"))
                if value is None:
                    self.problems[-1] = f"row {i} of {source}: {self.problems[-1]}"
                else:
                    values[name] = value
            lines.append(Line(id=f"l{i + 1}", values={n: values[n] for n in self.kind.lines if n in values}))
        if len(wrong := self.problems[before:]) > ROWS_TOLD:
            self.problems[before:] = [*wrong[:ROWS_TOLD], f"and {len(wrong) - ROWS_TOLD} more rows like these"]
        return lines

    def _whole(self, data: Table, *, cut_is_fine: bool) -> None:
        if not data.rows:
            self.problems.append(f"{{{data.source}}} has no rows")
        if len(data.rows) > self.kind.max_lines:
            self.problems.append(f"{{{data.source}}} has {len(data.rows)} rows, and a {self.name} takes "
                                 f"{self.kind.max_lines} at most: name a list of only those the person means")
        if self.kind.whole and (not data.whole or data.left_out):
            self.problems.append(f"{{{data.source}}} holds only part of its list, and a {self.name} goes as a whole: "
                                 "get the whole list")
        elif not data.whole and not cut_is_fine:
            self.problems.append(f"{{{data.source}}} was cut by its source: get the whole list, or only the rows the "
                                 "person means. If they want just the rows that came back, say cut_is_fine")
        elif not data.whole:
            self.caveats.append(f"Only {len(data.rows)} rows came back from the source, and there are more.")

    def _columns(self, data: Table, asked: Mapping[str, str], needed: Sequence[str]) -> dict[str, str]:
        """The column each line field is read from: the one named, or the one called like it."""
        unknown = [n for n in asked if n not in self.kind.lines]
        if unknown:
            self.problems.append(f"a line of a {self.name} has no field {', '.join(unknown)}; it has: "
                                 f"{', '.join(self.kind.lines)}")
        wanted = {n: asked.get(n) or n for n in needed}
        found, absent = column_keys(list(wanted.values()), data.rows)
        wrong = [n for n in needed if wanted[n] in absent and (self.kind.lines[n].required or n in asked)]
        if wrong and data.rows:
            there = ", ".join(k for k in dict.fromkeys(k for r in data.rows for k in r) if not k.startswith(UNIT))
            self.problems.append(f"say in `columns` which column of {{{data.source}}} holds {', '.join(wrong)}; its "
                                 f"columns are: {there}")
        return {n: found[c] for n, c in wanted.items() if c in found}

    def content(self, title: str | None, reason: str, fields: dict[str, Value], lines: list[Line]) -> Content:
        read = _sources(self.ctx, origins(self.refs, self.ctx.results))
        return Content(title=self.words("title", title) if title else self.kind.label,
                       reason=self.words("reason", reason), fields=fields, lines=lines, sources=read,
                       outside=outside_sources(self.ctx), caveats=self.caveats)


def _sources(ctx: RunContext, read: Sequence[Result]) -> list[DataSource]:
    return [DataSource(name=r.source or r.kind, read_at=r.fresh_at or r.measured_at,
                       caveats=[render(c, ctx.results, ctx.display).text for c in r.caveats]) for r in read]


def _about(name: str, kind: RequestKind) -> str:
    def said(fields: Mapping[str, RequestField]) -> str:
        return ", ".join(f"{n} ({'; '.join(_rules(f))})" for n, f in fields.items())

    parts = [f"- {name}: {kind.about or kind.label}."]
    parts += [f"Fields: {said(kind.fields)}."] if kind.fields else []
    parts += [f"Each line: {said(kind.lines)}."] if kind.lines else []
    return " ".join(parts)


def _rules(rules: RequestField) -> list[str]:
    said = [rules.label] if rules.label else []
    said.append(f"one of {', '.join(rules.choices)}" if rules.choices else rules.type)
    return said + ([] if rules.required else ["may be left out"])


def draft_request_tool(kinds: Mapping[str, RequestKind]) -> BaseTool:
    kind_type: Any = Literal[tuple(kinds)]
    args = create_model(
        "DraftRequest",
        kind=(kind_type, Field(description="which kind of request")),
        reason=(str, Field(description="why, for whoever approves it: they see this and the lines, not the chat. "
                                       "Figures as references in braces, a rule's number as it stands with its "
                                       "source behind it")),
        fields=(dict[str, Any], Field(default_factory=dict, description=(
            "values by field name: a held one by its reference, {q1.total}, or what the person said. A line's field "
            "given here is the same on every line"))),
        lines=(str | None, Field(default=None, description="the held list whose rows are its lines, e.g. {q1.rows}")),
        columns=(dict[str, str], Field(default_factory=dict, description=(
            "which column of that list holds each line field, where they are not called the same"))),
        title=(str | None, Field(default=None, description="only when the person gave it a name")),
        revises=(str | None, Field(default=None, description="a request of this chat to draft anew, e.g. req1: give "
                                                             "it in full")),
        cut_is_fine=(bool, Field(default=False, description="the person wants only the rows that came back of a list "
                                                            "its source cut")),
        quoted_from=(Quoted, None))

    async def draft_request(kind: str, reason: str, runtime: Runtime, fields: dict[str, Any] | None = None,
                            lines: str | None = None, columns: dict[str, str] | None = None, title: str | None = None,
                            revises: str | None = None, cut_is_fine: bool = False, quoted_from: Quoted = None
                            ) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        rules, given = kinds[kind], fields or {}
        book: RequestBook = ctx.service("requests")
        reading = Reading(ctx.display, masters_of(ctx))
        try:
            given, lines = _one_line(rules, given, lines)
            work = Drafting(ctx, rules, rules.label, allowed_numbers(ctx, messages_of(runtime), (), quoted_from),
                            reading, find_all(" ".join(strings([title, reason, given]))))
            earlier = _revised(ctx, revises, kind) if revises else None
            content = work.content(title, reason, work.fields(given),
                                   work.lines(lines, columns or {}, given, cut_is_fine=cut_is_fine))
            if work.problems:
                raise RequestError("; ".join(dict.fromkeys(work.problems)))
            if earlier is not None:
                made = await book.redraft(earlier, lambda request: redraft(
                    request, ctx.principal, content.model_copy(update={} if title else {"title": request.title}),
                    ctx.display))
            else:
                made = await book.draft(drafted(content, id="rq" + ctx.key_of(runtime.tool_call_id), kind=kind,
                                                rules=rules, person=ctx.principal, thread=ctx.thread_id))
        except KeystoneError as exc:
            return refused(f"Not drafted: {exc.advice}")
        totals = reading.totals(rules, made.included())
        result = hold(ctx, {"title": made.title, "kind": kind, "lines": len(made.lines),
                            **{f"total_{n}": v.value for n, v in totals.items()}},
                      kind="request", source=NAME, derived_from=work.refs,
                      units={"lines": "count", **{f"total_{n}": v.unit for n, v in totals.items() if v.unit}},
                      args={"request": made.id, "run": ctx.run_id, "sources": work.refs,
                            **({"revises": revises} if revises else {})})
        ctx.emit("request.drafted", request={"id": made.id, "kind": kind, "title": made.title, "ref": result.id})
        who = " or ".join([*rules.approvers.roles, *rules.approvers.people])
        return view_of(ctx, result, note=(
            f"A draft: nothing was sent, ordered or done. It is shown to the person with your answer. They check it "
            f"and send it, and then {who} decides. Say that it is ready for them to send, and no more than that."))

    said = "\n".join(_about(name, kind) for name, kind in kinds.items())
    return own_tool(draft_request, schema=args, holds=True, description=(
        "Draft a request that the person sends and somebody else approves. Get the data first. Draft one "
        f"only when the person asks for what a kind is for. Kinds:\n{said}"))


def _one_line(kind: RequestKind, fields: dict[str, Any], lines: str | None) -> tuple[dict[str, Any], str | None]:
    """A single line that was written out in `lines` belongs in `fields`."""
    try:
        said = json.loads(lines) if lines and lines.lstrip().startswith(("[", "{\"")) else None
    except ValueError:
        said = None
    line = said[0] if isinstance(said, list) and len(said) == 1 else said
    if isinstance(line, dict):
        return {**{n: value for n, value in line.items() if n in kind.lines}, **fields}, None
    if said is not None:
        raise RequestError("`lines` names one held list, such as {q1.rows}: lines are not written out",
                           fix="hold the list first (query), or draft one request for each line")
    return fields, lines


def _revised(ctx: RunContext, ref: str, kind: str) -> str:
    """The id of a request drafted earlier in the chat."""
    found = find_result(ref, ctx.results)
    if found is None or found[0].kind != "request":
        raise RequestError(f"'{ref}' is no request of this chat", fix="name one as req1")
    if found[0].value["kind"] != kind:
        raise RequestError(f"{found[0].id} is a {found[0].value['kind']}: its kind can't change", fix="draft a new one")
    return str(found[0].args["request"])
