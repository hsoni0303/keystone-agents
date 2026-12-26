"""A standing agent as it is kept: what a person asked to have watched or done, what its runs found, and what the person
was told of it."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.results import utcnow
from keystone.core.words import phrase

State = Literal["proposed", "on", "paused", "done"]
"""`proposed`: an agent drafted it and its person has not said yes; `done`: its one time has passed."""
Tell = Literal["changes", "always"]
Outcome = Literal["finished", "waiting", "failed", "cancelled"]
IfMissing = Literal["tell", "skip", "retry"]
Way = Literal["up", "down", "changed"]
MOVED = phrase("{what}: {now} (it was {before})")
MOVED_BY: dict[Way, str] = {
    "up": phrase("{what}: {now}, up by {by} (it was {before})"),
    "down": phrase("{what}: {now}, down by {by} (it was {before})"),
    "changed": phrase("{what}: {now}, changed by {by} (it was {before})")}


class StandingError(KeystoneError):
    """What a standing agent can't be, or a step it can't take now."""

    code = "standing.invalid"


class TooManyError(StandingError):
    code = "standing.too_many"


class StandingStateError(StandingError):
    """The step doesn't fit how it stands now."""

    code = "standing.state"


class Pause(BaseModel):
    why: str = Field(pattern=r"^[a-z][a-z_]{0,39}$")
    """`person`: they paused it; `signed_out`: they must sign in; `not_allowed`: they may not use the agent any more;
    `gone`: what it needs is not there; `all`: they paused everything; `unread`: they have not looked at what it told
    for long; or a reason of the project's own."""
    words: str = ""
    at: datetime = Field(default_factory=utcnow)
    until: datetime | None = None
    """From here on it goes on by itself."""


class Figure(BaseModel):
    """A value that a run read, as it is compared with the next one's."""

    what: str
    value: Any = None
    unit: str | None = None
    at: datetime | None = None
    """When it was read."""
    on: date | None = None
    """What day it was for the run."""
    cited: bool = False


class Moved(BaseModel):
    """A figure that is another one than before."""

    what: str
    before: str
    now: str
    by: str | None = None
    way: Way = "changed"
    since: datetime | None = None
    """When the value before was read."""

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        said = {"what": self.what, "now": self.now, "before": self.before}
        return display.say(MOVED_BY[self.way], **said, by=self.by) if self.by else display.say(MOVED, **said)


class Cause(BaseModel):
    """Why a run runs."""

    kind: str
    """The trigger's kind, or `now`: its person asked for it."""
    words: str = ""
    """What code found, for the run and for the person."""
    facts: dict[str, Any] = Field(default_factory=dict)
    hint: str = ""
    """What the run needs besides, and nobody reads: how to find what fired it."""
    about: list[str] = Field(default_factory=list)
    """The places of what fired it, so that a tool that finds them among others can say which they are."""
    brought: list[dict[str, Any]] = Field(default_factory=list)
    """What came with it. It is held for the run, so that the answer can cite it; `{ref}` in the hint names it."""
    outside: bool = False
    """People outside wrote what it brought."""


class NotWanted(BaseModel):
    """What its person wants to hear less of: they said so under a piece of its news."""

    id: str
    """The news."""
    text: str
    """How it began."""
    note: str = ""
    """In their words, what is too much."""
    at: datetime = Field(default_factory=utcnow)


class StandingAgent(BaseModel):
    id: str
    owner: str
    """Its person's hashed id."""
    person: dict[str, Any]
    """Who that is, without their token (`kept_person`)."""
    name: str
    goal: str
    """What to do each time, in the person's words."""
    entry: str
    """The agent that does it."""
    trigger: dict[str, Any]
    """Its `kind` and that kind's settings."""
    tell: Tell = "changes"
    drafts: bool = False
    """It may draft requests, mails and events, which wait for the person like any other."""
    asks: bool = False
    """It may ask its person, also whether it may do what waits for approval, and then waits for their answer."""
    repeat: bool = False
    """Code gives its last answer again with new figures, where it can (`keystone.standing.repeating`)."""
    keep: bool = False
    """It goes on also when nobody reads what it tells."""
    not_wanted: list[NotWanted] = Field(default_factory=list)
    needs: list[str] = Field(default_factory=list)
    """What has to be there before it works, as `page: https://…` (`keystone.standing.needs`)."""
    if_missing: IfMissing = "tell"
    """What happens when it isn't: its person is told, nothing, or it looks again a few times and tells them then."""
    depth: str | None = None
    """The step of the project's `depth:` it works at."""
    by_code: bool = False
    """Code set it up for its person, who has not used one of theirs for it."""
    script: dict[str, Any] | None = None
    """How."""
    not_repeated: str | None = None
    """Why its last run took the agent."""
    state: State = "on"
    paused: Pause | None = None
    watch: dict[str, Any] = Field(default_factory=dict)
    """What its trigger found when it last looked."""
    figures: dict[str, Figure] = Field(default_factory=dict)
    """What its runs read, as its person last knew it."""
    hook: str | None = None
    """The secret that calls of its webhook are signed with."""
    chat: str
    """The chat its runs are in, as its person knows it."""
    asked_in: str | None = None
    """The stored chat it was proposed in, while it is a proposal."""
    warnings: list[str] = Field(default_factory=list)
    failures: int = 0
    """Looks and runs in a row that went wrong."""
    trouble: str | None = None
    next_at: datetime | None = None
    due_at: datetime | None = None
    """What time the look that is being made was due, which may be long ago when nobody could make it."""
    last_run_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def kind(self) -> str:
        return str(self.trigger.get("kind"))


class StandingRun(BaseModel):
    id: str
    agent: str
    """The standing agent's id."""
    owner: str
    chat: str
    cause: Cause
    due_at: datetime
    ready_at: datetime
    """When it may begin: later than it was due after a try that failed."""
    started_at: datetime | None = None
    asked_at: datetime | None = None
    """Since when it waits for its person's answer in its chat."""
    ended_at: datetime | None = None
    tries: int = 0
    looked: int = 0
    """How often what it needs was looked for and was missing."""
    outcome: Outcome | None = None
    """None until it ended."""
    by: Literal["agent", "code"] = "agent"
    """Who gave the answer: `code` repeated the one before with new figures."""
    text: str = ""
    moved: list[Moved] = Field(default_factory=list)
    told: bool = False
    why: list[str] = Field(default_factory=list)
    """Why its person was told, or `same`."""
    error: str | None = None

    @property
    def working(self) -> bool:
        return self.started_at is not None and self.ended_at is None and self.asked_at is None

    @property
    def run_id(self) -> str:
        """The id this try has in its chat."""
        return f"{self.id}-{self.tries}"


class News(BaseModel):
    """What a person is told."""

    id: str
    owner: str
    agent: str
    name: str
    """The standing agent's name."""
    kind: Literal["news", "question", "trouble", "paused"] = "news"
    """What a run found; it waits for the person's answer in its chat; it could not do its work; or it stopped."""
    text: str
    moved: list[Moved] = Field(default_factory=list)
    why: list[str] = Field(default_factory=list)
    run: str | None = None
    run_id: str | None = None
    chat: str | None = None
    at: datetime = Field(default_factory=utcnow)
    seen_at: datetime | None = None
