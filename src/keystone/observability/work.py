"""What a run is made of, as those who watch it see it: a `Work` for the run and each agent, model call, tool call, step
and check in it, and the `Watcher`s that are told as each begins and ends."""

from __future__ import annotations

import hashlib
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from keystone.core.answers import AnswerRecord, Score
from keystone.core.events import Event
from keystone.core.run import RunContext

Kind = Literal["run", "agent", "model", "tool", "step", "check"]
OK = "ok"
FAILED = "failed"
CANCELLED = "cancelled"
WAITING = "waiting"
REFUSED = "refused"


@dataclass(eq=False)
class Work:
    """One piece of work, from when it begins to when it ends."""

    kind: Kind
    name: str
    """The agent, the model, the tool, or what is checked."""
    ctx: RunContext | None = None
    """The run it belongs to; None: a model call beside any run."""
    parent: Work | None = None
    agent: str = ""
    """The agent that does it."""
    call: str = ""
    """That agent's place in the team: its call id, '' for the one the person asked."""
    facts: dict[str, Any] = field(default_factory=dict)
    """What is known of it: see `keystone.observability.watching`. Texts of the person and the models are under
    `said` and `gave` and nowhere else."""
    outcome: str = OK
    error: str | None = None
    """The kind of what went wrong, never its words."""
    seconds: float = 0.0
    began: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    marks: dict[str, Any] = field(default_factory=dict)
    """What each watcher keeps with it."""

    def __post_init__(self) -> None:
        self._clock = time.perf_counter() - (time.time() - self.began)

    def within(self, other: Work) -> bool:
        """Whether this is part of `other`, however deep."""
        above = self.parent
        while above is not None and above is not other:
            above = above.parent
        return above is not None

    def elapsed(self) -> float:
        return time.perf_counter() - self._clock


@dataclass(frozen=True)
class Requested:
    """One HTTP request that the server has answered."""

    method: str
    route: str
    """The path as the app names it, `/threads/{thread_id}`: never what somebody typed."""
    status: int
    seconds: float


class Watcher:
    """Told of all work of all runs, in the process that does it, while it is done: answer fast and never wait. One that
    raises is logged and the run goes on. Your own: a subclass, under `observability.watchers`."""

    def began(self, work: Work) -> None:
        """It begins. `work.marks` is there to keep something until it ends."""

    def ended(self, work: Work) -> None:
        """It ended: `outcome`, `seconds` and all its `facts` are known."""

    def happened(self, event: Event, here: Work) -> None:
        """One of keystone's own events (`keystone.core.events.EVENT_TYPES`), in this work."""

    def requested(self, request: Requested) -> None:
        """The server answered a request; a stream once it ended."""

    def scored(self, answer: AnswerRecord, score: Score) -> None:
        """The person, or a judge, said what they think of an answer; or took it back (`score.withdrawn`)."""

    async def close(self) -> None:
        """Nothing more comes: send what is still held."""


HERE: ContextVar[Work | None] = ContextVar("keystone_work", default=None)
"""The innermost work going on in this task."""


def trace_id_of(run_id: str) -> str:
    """The id of a run's trace. It follows from the run, so whoever knows the run finds the trace, and every server that
    works on the run writes into the same one. (A run's id is no trace id itself: samplers go by an id's last half, and
    in a random UUID its first bits are always the same.)"""
    return hashlib.sha256(run_id.encode()).hexdigest()[:32]


def span_id_of(run_id: str, part: int) -> str:
    """The id of the span of one part of a run. A run has a new part each time its person answered it."""
    return hashlib.sha256(f"{run_id}:{part}".encode()).hexdigest()[:16]
