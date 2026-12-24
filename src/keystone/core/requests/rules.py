"""Who may do what with a request, and when. Each rule takes the request as it stands and gives it back changed, with
the step recorded; a store applies one at a time to one request, so of two people acting at once only one can win.

Agents draft, and change what they drafted while it is still with its owner. Everything else is a person's, and nobody
decides on a request of their own (G10, G11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import Field

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import NotFoundError
from keystone.core.principal import Principal
from keystone.core.requests.kinds import RequestField, RequestKind
from keystone.core.requests.record import (
    OPEN,
    Action,
    Change,
    Colleague,
    Content,
    NotYoursError,
    Request,
    RequestChangedError,
    RequestError,
    RequestStateError,
    Status,
    Step,
    Value,
)
from keystone.core.requests.values import Reading
from keystone.core.results import utcnow
from keystone.core.strict import Strict
from keystone.core.words import phrase

WORDS: dict[Status, str] = {
    "draft": "a draft with its owner", "sent": "waiting for approval", "sent_back": "sent back to its owner",
    "approved": "approved", "done": "done", "discarded": "discarded"}
LEFT_OUT, INCLUDED = phrase("left out"), phrase("included")
"""A line of a request, in what was changed."""


class Edit(Strict):
    """What a person changes; what is left out stays."""

    title: str | None = None
    reason: str | None = None
    fields: dict[str, Any] = Field(default_factory=dict)
    lines: dict[str, dict[str, Any]] = Field(default_factory=dict)
    """New values by line and field: `{l2: {copies: 3}}`."""
    left_out: list[str] | None = None
    """The lines that don't go: all of them, not only new ones."""
    approver: str | None = None
    """The user id of the one colleague it is for; empty: anyone who may approve it."""


def owns(request: Request, person: Principal) -> bool:
    return (request.workspace, request.owner.user_id) == (person.workspace, person.user_id)


def may_decide(request: Request, person: Principal) -> bool:
    """Whether the request is this person's to decide on, whenever it is sent."""
    if request.workspace != person.workspace or owns(request, person):
        return False
    if request.approver is not None and request.approver.user_id != person.user_id:
        return False
    return person.user_id in request.people or bool(set(request.roles) & person.roles)


def _decided(request: Request, person: Principal) -> bool:
    return (request.workspace == person.workspace and request.decided_by is not None
            and request.decided_by.user_id == person.user_id)


def visible(request: Request, person: Principal) -> bool:
    return owns(request, person) or _decided(request, person) or (request.status == "sent"
                                                                  and may_decide(request, person))


def allowed(request: Request, person: Principal) -> list[Action]:
    """What this person can do with it now."""
    actions: list[Action] = []
    if owns(request, person):
        actions += ["edit", "send", "discard"] if request.status in OPEN else []
        actions += ["withdraw"] if request.status == "sent" else []
    if request.status == "sent" and may_decide(request, person):
        actions += ["approve", "send_back"]
    if request.status == "approved" and _decided(request, person):
        actions += ["send_back"]
    if request.status in ("approved", "done") and (owns(request, person) or _decided(request, person)):
        actions += ["record"]
    return actions


def _check(request: Request, person: Principal, action: Action, version: int | None = None) -> None:
    if not visible(request, person):
        raise NotFoundError(f"no request '{request.id}'")
    if version is not None and version != request.version:
        raise RequestChangedError("the request was changed since you opened it", fix="look at it again")
    if action in allowed(request, person):
        return
    if action in ("approve", "send_back") and owns(request, person):
        raise NotYoursError("nobody decides on a request of their own")
    if action in ("edit", "send", "discard", "withdraw") and not owns(request, person):
        raise NotYoursError("only the one who asks can do this")
    raise RequestStateError(f"the request is {WORDS[request.status]}")


def _step(request: Request, action: Action, person: Principal, status: Status, *, note: str = "",
          changes: Sequence[Change] = (), through: Literal["person", "agent"] = "person", **fields: Any) -> Request:
    now = utcnow()
    step = Step(action=action, by=Colleague.of(person), through=through, at=now, status=status,
                version=request.version + 1, note=note.strip(), changes=list(changes))
    return request.model_copy(update={**fields, "status": status, "version": step.version, "updated_at": now,
                                      "steps": [*request.steps, step]})


def drafted(content: Content, *, id: str, kind: str, rules: RequestKind, person: Principal, thread: str | None
            ) -> Request:
    """A new request, with the person whose question it was drafted on."""
    owner = Colleague.of(person)
    request = Request(**dict(content), id=id, workspace=person.workspace, kind=kind, label=rules.label, owner=owner,
                      roles=rules.approvers.roles, people=rules.approvers.people, thread=thread)
    first = Step(action="draft", by=owner, through="agent", at=request.created_at, status="draft", version=1)
    return request.model_copy(update={"steps": [first]})


def redraft(request: Request, person: Principal, content: Content, display: Display = DEFAULT_DISPLAY) -> Request:
    """The agent drafts it anew, on its owner's question."""
    _check(request, person, "edit")
    changes = _changes(request, content, display)
    if not changes:
        return request
    return _step(request, "edit", person, request.status, changes=changes, through="agent", **dict(content))


def edit(request: Request, person: Principal, asked: Edit, kind: RequestKind, reading: Reading,
         approver: Colleague | None = None, version: int | None = None) -> Request:
    """The owner's own changes. `approver` is the colleague `asked.approver` names."""
    _check(request, person, "edit", version)
    lines = {line.id: line for line in request.lines}
    unknown = [i for i in (*asked.lines, *(asked.left_out or [])) if i not in lines]
    if unknown:
        raise RequestError(f"no line '{unknown[0]}'", fix=f"the lines are: {', '.join(lines) or 'none'}")
    for line_id, given in asked.lines.items():
        line = lines[line_id]
        lines[line_id] = line.model_copy(update={"values": _values(line.values, given, kind.lines, reading)})
    if asked.left_out is not None:
        if kind.whole and asked.left_out:
            raise RequestError(f"a {request.label} goes as a whole: no line can be left out")
        lines = {i: line.model_copy(update={"left_out": i in asked.left_out}) for i, line in lines.items()}
    content = Content(
        title=_said("title", asked.title, request.title), reason=_said("reason", asked.reason, request.reason),
        fields=_values(request.fields, asked.fields, kind.fields, reading), lines=list(lines.values()),
        sources=request.sources, outside=request.outside, caveats=request.caveats)
    changes = _changes(request, content, reading.display)
    named = request.approver if asked.approver is None else approver if asked.approver else None
    if named is not None and named.user_id == person.user_id:
        raise NotYoursError("nobody decides on a request of their own", fix="name a colleague")
    if named != request.approver:
        changes.append(Change(what="approver", before=str(request.approver or ""), after=str(named or "")))
    return _step(request, "edit", person, request.status, changes=changes, approver=named, **dict(content)) \
        if changes else request


def _said(what: str, new: str | None, old: str) -> str:
    if new is None:
        return old
    if not new.strip():
        raise RequestError(f"the {what} is empty")
    return new.strip()


def _values(held: Mapping[str, Value], given: Mapping[str, Any], rules: Mapping[str, RequestField], reading: Reading
            ) -> dict[str, Value]:
    """`held` with the values a person wrote. A figure stays in the unit it was in; one that reads the same is still
    the one from the data."""
    unknown = [name for name in given if name not in rules]
    if unknown:
        raise RequestError(f"there is no field '{unknown[0]}'", fix=f"the fields are: {', '.join(rules) or 'none'}")
    values = dict(held)
    for name, raw in given.items():
        before = held.get(name)
        new = reading.value(name, rules[name], raw, unit=before.unit if before else None)
        if before is None or new.shown != before.shown:
            values[name] = new
    return values


def _changes(before: Content, after: Content, display: Display) -> list[Change]:
    """What is different, in the words a reader sees."""
    def of(content: Content) -> dict[str, str]:
        said = {"title": content.title, "reason": content.reason}
        said |= {name: value.shown for name, value in content.fields.items()}
        for line in content.lines:
            said |= {f"{line.id}.{name}": value.shown for name, value in line.values.items()}
            said[line.id] = display.say(LEFT_OUT if line.left_out else INCLUDED)
        return said

    old, new = of(before), of(after)
    return [Change(what=what, before=old.get(what, ""), after=new.get(what, ""))
            for what in dict.fromkeys((*old, *new)) if old.get(what, "") != new.get(what, "")]


def send(request: Request, person: Principal, kind: RequestKind, version: int | None = None) -> Request:
    _check(request, person, "send", version)
    if request.lines and not request.included():
        raise RequestError("every line is left out: there is nothing to ask for")
    return _step(request, "send", person, "sent", roles=kind.approvers.roles, people=kind.approvers.people,
                 decided_by=None)


def withdraw(request: Request, person: Principal, note: str = "") -> Request:
    """Take it back before anyone decided. It is a draft again."""
    _check(request, person, "withdraw")
    return _step(request, "withdraw", person, "draft", note=note)


def discard(request: Request, person: Principal) -> Request:
    _check(request, person, "discard")
    return _step(request, "discard", person, "discarded")


def approve(request: Request, person: Principal, version: int, note: str = "") -> Request:
    """`version` is the one the person read: what they didn't see they can't approve."""
    _check(request, person, "approve", version)
    return _step(request, "approve", person, "approved", note=note, decided_by=Colleague.of(person))


def send_back(request: Request, person: Principal, version: int, note: str) -> Request:
    """Back to its owner, with what to change. Whoever approved it can still do this until it is recorded as done."""
    _check(request, person, "send_back", version)
    if not note.strip():
        raise RequestError("say in the note what should change")
    return _step(request, "send_back", person, "sent_back", note=note, decided_by=Colleague.of(person))


def record(request: Request, person: Principal, kind: RequestKind | None, written: str, note: str = "") -> Request:
    """It was carried out. Recording again corrects what was written."""
    _check(request, person, "record")
    if not written.strip() and (kind is None or kind.record.required):
        raise RequestError(f"give the {kind.record.label if kind else 'reference'}")
    changes = [Change(what="record", before=request.record or "", after=written.strip())]
    return _step(request, "record", person, "done", note=note, changes=changes, record=written.strip() or None)
