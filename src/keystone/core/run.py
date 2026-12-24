"""The run context: one object per agent invocation, carried through LangGraph's runtime context. It holds who is
asking, the run's result store, the steering mailboxes and a frame saying which agent is running, for whom, where in
the team. Nested teams each get their own frame; nothing per request lives in module globals (G15)."""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.events import Event, send
from keystone.core.features import Features
from keystone.core.mailbox import Mailbox
from keystone.core.pack import Pack
from keystone.core.principal import ANONYMOUS, Principal
from keystone.core.results import InMemoryResultStore, Results, ResultStore

UNATTENDED = "unattended"
"""The service that says a run has nobody there, and why it runs."""


@dataclass(frozen=True)
class Frame:
    """One agent invocation's place: its name, its call id under its parents (`research1.web1`), its depth."""

    agent: str
    call_id: str = ""
    kind: str = "worker"
    depth: int = 0
    parent: Frame | None = None

    def under(self, name: str = "") -> str:
        """The whole id of a call this agent makes: `web1` of `research1` is `research1.web1`. Without a name, what the
        ids of all its calls begin with."""
        return f"{self.call_id}.{name}" if self.call_id else name


class StopSignal:
    """Asks a whole run to stop its work and answer with what it has. Writes in progress are counted, so that nobody
    stops one halfway."""

    def __init__(self) -> None:
        self.asked = False
        self._writes = 0
        self._lock = threading.Lock()

    @contextmanager
    def writing(self) -> Iterator[None]:
        with self._lock:
            self._writes += 1
        try:
            yield
        finally:
            with self._lock:
                self._writes -= 1

    @property
    def busy_writing(self) -> bool:
        return self._writes > 0


class Keeper(Protocol):
    """Saves what a run holds, so that it can go on in another process."""

    async def save(self) -> None: ...

    async def goes_on(self) -> None:
        """The run is about to do its next step."""

    async def hand_over(self) -> None:
        """This process is about to stop the run for another one to go on with."""


@dataclass
class RunContext:
    principal: Principal = ANONYMOUS
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    thread_id: str | None = None
    store: ResultStore = field(default_factory=InMemoryResultStore)
    frame: Frame = field(default_factory=lambda: Frame(agent="root", kind="orchestrator"))
    mailbox: Mailbox = field(default_factory=Mailbox)
    stop: StopSignal = field(default_factory=StopSignal)
    display: Display = field(default_factory=lambda: DEFAULT_DISPLAY)
    features: Features = field(default_factory=Features)
    services: dict[str, Any] = field(default_factory=dict)
    running_calls: dict[str, str] = field(default_factory=dict)
    deadline: float | None = None
    keeper: Keeper | None = None
    """None: what the run holds ends with the process."""
    incognito: bool = False
    """The chat reads nothing that is remembered of the person, and nothing of it is remembered."""

    @property
    def results(self) -> Results:
        """The result store seen from this frame (ids relative to its call)."""
        return Results(self.store, self.frame.call_id)

    def child(self, agent: str, call_id: str, kind: str = "worker") -> RunContext:
        """The context for a member invoked under this one: same person, store and mailboxes, a new frame. Its
        services start as a copy of this one's (shared objects stay shared; per-agent entries don't leak up)."""
        frame = Frame(agent=agent, call_id=self.frame.under(call_id), kind=kind, depth=self.frame.depth + 1,
                      parent=self.frame)
        return replace(self, frame=frame, services=dict(self.services))

    @property
    def alone(self) -> bool:
        """Nobody is there: it runs because it is due, or because something happened."""
        return self.service(UNATTENDED) is not None

    def key_of(self, call_id: str | None) -> str:
        """Names a tool call of this chat: the same when it runs again after its process died, so that what it makes
        is made once."""
        return hashlib.sha256(f"{self.thread_id}:{self.frame.call_id}:{call_id}".encode()).hexdigest()[:20]

    @property
    def pack(self) -> Pack | None:
        """What the project's pack says; None without one."""
        found: Pack | None = self.service("pack")
        return found

    def service(self, name: str, default: Any = None) -> Any:
        return self.services.get(name, default)

    def time_left(self) -> float | None:
        return None if self.deadline is None else self.deadline - time.monotonic()

    def emit(self, type_: str, **data: Any) -> Event:
        event = Event(type=type_, data=data, run_id=self.run_id, agent=self.frame.agent,
                      call_id=self.frame.call_id or None)
        send(event)
        return event


_BY_THREAD: OrderedDict[str, RunContext] = OrderedDict()
_BY_THREAD_MAX = 256
_BY_THREAD_LOCK = threading.Lock()


def _thread_id() -> str | None:
    try:
        from langgraph.config import get_config

        return (get_config().get("configurable") or {}).get("thread_id")
    except (RuntimeError, ImportError):
        return None


def current(runtime: Any) -> RunContext:
    """The run context from a LangGraph runtime or tool runtime. A graph run without `context=` gets one context per
    conversation thread (anonymous, development use); with neither a context nor a thread id it is refused."""
    context = getattr(runtime, "context", None)
    if isinstance(context, RunContext):
        return context
    thread = _thread_id()
    if thread is None:
        raise KeystoneError(
            "this keystone graph was run without a run context",
            fix="pass context=ks.context(user=...) to invoke/stream, or a thread_id in the config",
        )
    with _BY_THREAD_LOCK:
        if thread not in _BY_THREAD:
            _BY_THREAD[thread] = RunContext(thread_id=thread)
            while len(_BY_THREAD) > _BY_THREAD_MAX:
                _BY_THREAD.popitem(last=False)
        return _BY_THREAD[thread]
