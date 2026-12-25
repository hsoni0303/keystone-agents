"""A request: what an agent drafted for a person to send, and everything people did with it since."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError, PermissionDeniedError
from keystone.core.principal import Principal
from keystone.core.results import utcnow
from keystone.core.words import phrase

Status = Literal["draft", "sent", "sent_back", "approved", "done", "discarded"]
Action = Literal["draft", "edit", "send", "withdraw", "discard", "approve", "send_back", "record"]
Verdict = Literal["better", "same", "worse", "mixed", "unread"]
VERDICTS: dict[Verdict, str] = {
    "better": phrase("better"), "same": phrase("as it was"), "worse": phrase("worse"),
    "mixed": phrase("better for some, worse for others"), "unread": phrase("can't be told")}
FIGURE, UNREAD = phrase("{what}: {verdict} ({then} then, {now} now)"), phrase("{what}: {verdict} ({why})")
AFTER_A_DAY = phrase("{request}, a day after it was carried out: {verdict}")
AFTER_DAYS = phrase("{request}, {days} days after it was carried out: {verdict}")
MORE = phrase("and {} more")
MOST_TOLD = 20
"""Of the lines of an outcome."""
OPEN: tuple[Status, ...] = ("draft", "sent_back")
"""With its owner: it can be changed, sent or discarded."""


class RequestError(KeystoneError):
    """What a request can't hold, or a step it can't take as asked."""

    code = "request.invalid"


class RequestStateError(RequestError):
    """The step doesn't fit where the request is now."""

    code = "request.state"


class RequestChangedError(RequestError):
    """The request is no longer what the person was looking at."""

    code = "request.changed"


class NotYoursError(PermissionDeniedError):
    """This person may see the request, and may not do this to it."""

    code = "request.not_yours"


class Colleague(BaseModel):
    user_id: str
    name: str | None = None

    @classmethod
    def of(cls, person: Principal) -> Colleague:
        return cls(user_id=person.user_id, name=person.name)

    def __str__(self) -> str:
        return self.name or self.user_id


class Value(BaseModel):
    value: Any = None
    unit: str | None = None
    shown: str = ""
    ref: str | None = None
    """Where it was copied from, as the run held it; None: the person's own."""


class Line(BaseModel):
    id: str
    values: dict[str, Value]
    left_out: bool = False


class Source(BaseModel):
    """Data the request rests on."""

    name: str
    read_at: datetime | None = None
    caveats: list[str] = Field(default_factory=list)


class Change(BaseModel):
    what: str
    """`reason`, `title`, `approver`, a field's name, or a line's (`l2.copies`, `l2`)."""
    before: str = ""
    after: str = ""


class Step(BaseModel):
    action: Action
    by: Colleague
    through: Literal["person", "agent"] = "person"
    """`agent`: an agent did it on this person's question."""
    at: datetime = Field(default_factory=utcnow)
    status: Status
    """Where the request was after it."""
    version: int
    note: str = ""
    changes: list[Change] = Field(default_factory=list)


class Content(BaseModel):
    """What a request asks for."""

    title: str
    reason: str
    fields: dict[str, Value] = Field(default_factory=dict)
    lines: list[Line] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    outside: list[str] = Field(default_factory=list)
    """What people outside wrote that the run had read: something there may be what asked for this."""
    caveats: list[str] = Field(default_factory=list)


class LineOutcome(BaseModel):
    """A figure of one line, or of the whole request, then and now."""

    what: str
    verdict: Verdict
    then: str = ""
    then_at: datetime | None = None
    now: str = ""
    now_at: datetime
    why: str = ""
    """Why it can't be told."""

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        said = {"what": self.what, "verdict": display.say(VERDICTS[self.verdict])}
        return display.say(UNREAD, **said, why=self.why) if self.why else \
            display.say(FIGURE, **said, then=self.then, now=self.now)


class Outcome(BaseModel):
    """Whether it worked, as code read it some time after it was carried out."""

    label: str
    days: int
    """How long after."""
    verdict: Verdict
    lines: list[LineOutcome]
    at: datetime

    @property
    def text(self) -> str:
        return self.words()

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        """As a person reads it, with its first lines."""
        verdict = display.say(VERDICTS[self.verdict])
        head = display.say(AFTER_A_DAY, request=self.label, verdict=verdict) if self.days == 1 else \
            display.say(AFTER_DAYS, request=self.label, days=self.days, verdict=verdict)
        lines = [line.words(display) for line in self.lines[:MOST_TOLD]]
        more = [display.say(MORE, len(self.lines) - MOST_TOLD)] if len(self.lines) > MOST_TOLD else []
        return "\n".join([head, *(f"- {line}" for line in (*lines, *more))])


class Request(Content):
    id: str
    workspace: str = "default"
    kind: str
    label: str
    owner: Colleague
    status: Status = "draft"
    version: int = 1
    roles: list[str] = Field(default_factory=list)
    people: list[str] = Field(default_factory=list)
    """Who may approve it, as its kind said when it was last sent (or drafted)."""
    approver: Colleague | None = None
    """The one colleague it is for; None: anyone who may approve it."""
    decided_by: Colleague | None = None
    record: str | None = None
    """What was written down when it was carried out."""
    outcome: Outcome | None = None
    """What a look back found (`outcome` of its kind)."""
    steps: list[Step] = Field(default_factory=list)
    thread: str | None = None
    """The stored chat it was drafted in; None once that chat was deleted."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def included(self) -> list[Line]:
        return [line for line in self.lines if not line.left_out]

    def sent_back_with(self) -> str:
        """The approver's note, while the request is back with its owner."""
        last = next((s for s in reversed(self.steps) if s.action == "send_back"), None)
        return last.note if last is not None and self.status == "sent_back" else ""
