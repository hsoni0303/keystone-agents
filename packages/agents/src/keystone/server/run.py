"""One run as the server holds it: its events so far, how it ended, and how it is written down."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from ag_ui.core import BaseEvent, CustomEvent, EventType, RunErrorEvent
from ag_ui.core import Event as AnyEvent
from pydantic import TypeAdapter

from keystone.core.errors import told
from keystone.core.events import Event
from keystone.core.mailbox import Letter
from keystone.server.errors import RETRY_S, Refused
from keystone.storage import RunRecord

log = logging.getLogger("keystone.server")

RunKey = tuple[str, str]
Outcome = Literal["finished", "waiting", "failed", "cancelled"]
KEEPALIVE = None
"""What `follow` yields when nothing happened for a while: the caller writes an SSE comment."""
INTERRUPT = "on_interrupt"
"""The adapter's event for a run that waits on the person."""
LAST = frozenset({EventType.RUN_FINISHED, EventType.RUN_ERROR})
_EVENT: TypeAdapter[Any] = TypeAdapter(AnyEvent)


def as_kept(event: BaseEvent) -> str:
    return event.model_dump_json(by_alias=True, exclude_none=True)


def from_kept(event: dict[str, Any]) -> BaseEvent:
    found: BaseEvent = _EVENT.validate_python(event)
    return found


def as_custom(event: Event) -> CustomEvent:
    """One of keystone's own events as clients get it. Each is made here, so all have one shape: what it holds is in
    `value.data`, beside the agent and the time."""
    return CustomEvent(type=EventType.CUSTOM, name=event.name, value=event.model_dump(mode="json"))


def run_failed(exc: BaseException) -> RunErrorEvent:
    """The event that ends a run that went wrong."""
    log.error("a run failed", exc_info=exc)
    code, words = told(exc)
    return RunErrorEvent(type=EventType.RUN_ERROR, message=words, code=code)


def nobody() -> list[Letter]:
    return []


async def nothing() -> None:
    pass


@dataclass
class Run:
    key: RunKey
    agent: str = ""
    leaving: Callable[[], list[Letter]] = nobody
    """Called as the run ends: takes no more messages from the person and gives back those nobody read."""
    hand_over: Callable[[], Awaitable[None]] = nothing
    """Called before the run is stopped here for another server to go on with."""
    events: list[BaseEvent] = field(default_factory=list)
    unwritten: list[BaseEvent] = field(default_factory=list)
    """Events the database does not have yet, so nobody has seen them."""
    person: dict[str, Any] = field(default_factory=dict)
    """Whose it is (`kept_person`)."""
    request: dict[str, Any] = field(default_factory=dict)
    """What it was asked, as another server would need it."""
    watched: bool = False
    """Somebody saw how it ended, on this server."""
    outcome: Outcome | None = None
    """How it ended, from the moment it is ending; None while it works."""
    unread: list[Letter] = field(default_factory=list)
    waits: bool = False
    handed_over: bool = False
    """Another server goes on with it: here it stops without an end."""
    stored: bool = True
    """The database takes its events."""
    recorded: bool = False
    """The database knows how it ended."""
    over: bool = False
    """Nothing more comes from it."""
    done: bool = False
    """And all of it can be seen."""
    began: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    task: asyncio.Task[None] | None = None
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    to_write: asyncio.Event = field(default_factory=asyncio.Event)

    async def add(self, *events: BaseEvent) -> None:
        async with self.changed:
            self.events.extend(events)
            self.changed.notify_all()

    async def close(self) -> None:
        async with self.changed:
            self.done = True
            self.finished_at = time.monotonic()
            self.changed.notify_all()


class RunBusyError(Refused):
    """The thread already has a run going."""

    def __init__(self, running: Run | RunRecord) -> None:
        super().__init__(409, "run.busy", "this thread already has a run going: follow it, or queue the question",
                         run_id=running.key[1])


class RunsFullError(Refused):
    """Their person has as many runs going as they may (`server.limits.runs_at_once`)."""

    def __init__(self, most: int) -> None:
        super().__init__(429, "run.too_many", f"{most} of your questions are being worked on already",
                         fix="wait until one is answered, or stop one", retry_after=RETRY_S, most=most)


def id_used() -> Refused:
    return Refused(409, "run.id_used", "a run id is new for each run: this one is another run's")


def last_event_id(header: str | None, query: Any = None) -> int:
    """The last event the client saw, from `Last-Event-ID` or `?after=`; 0 for none."""
    for value in (header, query):
        if value is not None and str(value).strip().isdigit():
            return int(str(value).strip())
    return 0
