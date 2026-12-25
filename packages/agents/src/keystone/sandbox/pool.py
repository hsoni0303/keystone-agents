"""Every sandbox of a server, and where the next one comes from. A task takes one that stands ready, else one is started
at the place with most room; when its sandbox fails it gets another at once, and the failed one is cleared away behind
its back. Each is used by one person, once, and thrown away.

Each place has a thread of its own that looks after it: a place that hangs keeps no other waiting. The thread asks the
sandboxes there whether they are alive (which also keeps them so, see `docker.py`), fills up those that stand ready,
tries the place again when it was left out, and removes what is done with."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import Context
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

from pydantic import BaseModel

from keystone.core.errors import described
from keystone.core.events import Event, send
from keystone.models import ModelQueue
from keystone.sandbox.config import FILES, ROLE, SandboxConfig
from keystone.sandbox.harness import Harness, SandboxGoneError
from keystone.sandbox.lease import Lease
from keystone.sandbox.life import Cause, answers, ended, started
from keystone.sandbox.places import Place, PlaceState, best
from keystone.sandbox.shell import SandboxError

log = logging.getLogger("keystone.sandbox")
LOOK_S = 20.0
MOST_STARTING = 4
"""Spares started side by side at one place."""
EVERYBODY = 1_000_000

Use = Literal["running", "ready", "chats"]


@dataclass(eq=False)
class Held:
    """A started sandbox, and what it is used for."""

    place: Place
    box: Any
    use: Use
    harness: Harness | None = None
    ends: float = field(default=float("inf"))
    """A spare is replaced then: the rest of its life is as long as a task may take."""


class SandboxState(BaseModel):
    """How a server's sandboxes are: for a page that shows it, or for what measures it."""

    ready: int
    running: int
    chats: int
    waiting: int
    """Tasks that wait for a sandbox."""
    left_out: int
    """Places that can't be used now."""
    started: int
    """Sandboxes started since the server began; `moved` and `failed` count from then too."""
    moved: dict[str, int]
    """Tasks and chats that went on in another sandbox, by why: stopped, memory, ended, late."""
    failed: int
    """Sandboxes that did not start or never answered."""
    places: list[PlaceState]


class Sandboxes:
    def __init__(self, config: SandboxConfig, project: str = "") -> None:
        self.config = config
        self.places = [Place(given, config, project) for given in config.placed()]
        self.turns = ModelQueue(sum(p.most for p in self.places))
        """Whose turn it is, fairly between people."""
        self._lock = threading.Lock()
        self._held: dict[int, Held] = {}
        self._done_with: list[Held] = []
        self._threads: list[threading.Thread] = []
        self._starters: list[threading.Thread] = []
        self._closing = threading.Event()
        self._started = self._failed = 0
        self._moved: Counter[str] = Counter()

    # what a task and a chat ask for

    @asynccontextmanager
    async def lease(self, person: str) -> AsyncIterator[Lease]:
        """A sandbox for one task, once it is this person's turn; ended with the task, whatever happens to it."""
        async with self.turns.slot(person):
            lease = Lease(self)
            try:
                await lease.take()
                yield lease
            finally:
                await asyncio.shield(lease.end())

    def take(self, avoid: Place | None = None) -> Held | None:
        """A started sandbox for a task that has its turn, rather not at `avoid`; None when there is no room just now.
        One place after another is tried before the task hears of a failure."""
        self.open()
        while (spare := self._spare(avoid)) is not None:
            if answers(spare.box):
                return spare
            self.give_back(spare)
        return self._start_anywhere("running", avoid)

    def chat(self) -> Any:
        """A started sandbox for a chat's files."""
        self.open()
        held = self._start_anywhere("chats", None)
        assert held is not None  # a chat's sandbox needs no room
        return held.box

    def end_chat(self, box: Any) -> None:
        if (held := self._held.get(id(box))) is not None:
            self.give_back(held, now=True)

    def chat_failed(self, box: Any, cause: Cause) -> None:
        with self._lock:
            self._moved[cause] += 1
        if (held := self._held.get(id(box))) is not None:
            self.give_back(held)

    def give_back(self, held: Held, *, now: bool = False, spare: bool = False) -> None:
        """Be done with a sandbox. `now`: only return when it is gone. `spare`: unless it has been taken meanwhile."""
        with self._lock:
            if (spare and held.use != "ready") or self._held.pop(id(held.box), None) is None:
                return
            if not now:
                self._done_with.append(held)
        if now:
            _end(held)
        with self._lock:
            self._count(held.place, held.use, -1)
            self._fit()
        held.place.wake.set()

    def failed(self, held: Held, gone: SandboxGoneError) -> None:
        """A task's sandbox is gone."""
        with self._lock:
            self._moved[gone.cause] += 1
        if gone.cause == "stopped" and held.harness is not None and not held.harness.has_answered:
            self._note_failure(held.place, gone)
        self.give_back(held)

    def state(self) -> SandboxState:
        with self._lock:
            places = [place.state() for place in self.places]
            return SandboxState(
                ready=sum(p.ready for p in places), running=sum(p.running for p in places),
                chats=sum(p.chats for p in places), waiting=self.turns.waiting,
                left_out=sum(p.out_for is not None for p in places), started=self._started, moved=dict(self._moved),
                failed=self._failed, places=places)

    # starting

    def _spare(self, avoid: Place | None) -> Held | None:
        with self._lock:
            spares = [h for h in self._held.values() if h.use == "ready" and not h.place.is_out]
            if not spares:
                return None
            chosen = min(spares, key=lambda h: (h.place is avoid, h.ends))
            self._count(chosen.place, "ready", -1)
            self._count(chosen.place, "running", 1)
            chosen.use = "running"
        chosen.place.wake.set()
        return chosen

    def _start_anywhere(self, use: Use, avoid: Place | None) -> Held | None:
        tried: list[Place] = []
        last: SandboxError | None = None
        while True:
            with self._lock:
                left = [p for p in self.places if not p.is_out and p not in tried]
                if not left:
                    raise last or self._nowhere()
                fits = [p for p in left if use == "chats" or p.room > 0]
                if not fits:
                    return None
                place = best(fits, avoid)
                self._count(place, use, 1)
            try:
                return self._start(place, use)
            except SandboxError as exc:
                last = exc
                tried.append(place)

    def _start(self, place: Place, use: Use) -> Held:
        """Start a sandbox at a place where it was counted already."""
        role = FILES if use == "chats" else ROLE
        life = self.config.profile(role).timeout_s
        spare = use == "ready"
        running, box = False, None
        try:
            box = place.make(role, longer_s=life if spare else 0)
            started(box)
            running = True
            harness = Harness(box, self.config.data_task, self.config.profile(role), partial(self._works, place)) \
                if use != "chats" else None
            if spare and harness is not None:
                harness.warm()
        except Exception as exc:
            with self._lock:
                self._count(place, "starting" if spare else use, -1)
                self._fit()
                if running:
                    self._done_with.append(Held(place, box, use))
            self._note_failure(place, exc)
            if isinstance(exc, SandboxError):
                raise
            raise SandboxError(f"the sandbox did not start: {described(exc)}") from exc
        held = Held(place, box, use, harness, time.monotonic() + life if spare else float("inf"))
        with self._lock:
            self._started += 1
            self._held[id(box)] = held
            if spare:
                self._count(place, "starting", -1)
                self._count(place, "ready", 1)
        return held

    @staticmethod
    def _count(place: Place, use: Use | Literal["starting"], by: int) -> None:
        setattr(place, use, getattr(place, use) + by)

    def _works(self, place: Place) -> None:
        with self._lock:
            place.works()

    def _note_failure(self, place: Place, exc: BaseException) -> None:
        with self._lock:
            self._failed += 1
            out = place.failed(exc)
            self._fit()
        if out:
            self._tell_out(place)

    def _tell_out(self, place: Place) -> None:
        why, seconds = place.why.message if place.why else "", round((place.out_until or 0) - time.monotonic())
        log.warning("no sandboxes at %s for %d seconds: %s", place.name, seconds, why)
        place.wake.set()  # its thread waits until it is to be tried again
        _tell(Event(type="sandbox.left_out", data={"place": place.name, "why": why, "seconds": seconds}))

    def _nowhere(self) -> SandboxError:
        """What a person is told while every place is left out; each is tried again soon, now that somebody asks."""
        for place in self.places:
            place.ask_again()
        why = "; ".join(f"{p.name}: {p.why.message}" for p in self.places if p.why)
        fix = next((p.why.fix for p in self.places if p.why and p.why.fix), None)
        return SandboxError(f"no sandbox can be started now ({why})", fix=f"{fix + '. ' if fix else ''}It is being "
                            "tried again: ask once more in a minute")

    def _fit(self) -> None:
        """As many tasks at once as the places that can be used take. With none left, everybody who waits is let in, to
        be told so at once."""
        there = [p for p in self.places if not p.is_out]
        self.turns.resize(sum(p.most for p in there) + sum(p.running for p in self.places if p.is_out)
                          if there else EVERYBODY)

    # looking after the places

    def open(self) -> None:
        """Look after the places from now on, and have `ready` sandboxes started."""
        with self._lock:
            if self._threads:
                return
            self._closing = threading.Event()
            self._threads = [threading.Thread(target=self._keep, args=(place, self._closing), daemon=True,
                                              name=f"keystone-sandboxes-{place.name}") for place in self.places]
            for thread in self._threads:
                thread.start()

    def close(self) -> None:
        """End every sandbox. The next task opens it all again."""
        with self._lock:
            threads, self._threads = self._threads, []
            self._closing.set()
        for place in self.places:
            place.wake.set()
        for thread in (*threads, *self._starters):
            thread.join()
        with self._lock:
            held = list(self._held.values())
        for one in held:
            self.give_back(one)
        for place in self.places:
            self._clear(place)

    def _keep(self, place: Place, closing: threading.Event) -> None:
        looked, begun = 0.0, False
        while not closing.is_set():
            place.wake.clear()
            try:
                if not begun:
                    begun = True
                    place.tidy()
                self._clear(place)
                if time.monotonic() - looked >= LOOK_S:
                    looked = time.monotonic()
                    self._look(place)
                if place.out_until is not None and time.monotonic() >= place.out_until:
                    self._try(place)
                self._fill(place, closing)
            except Exception:
                log.exception("looking after the sandboxes at %s failed", place.name)
            soon = LOOK_S if place.out_until is None else place.out_until - time.monotonic()
            place.wake.wait(min(LOOK_S, max(0.01, soon)))

    def _clear(self, place: Place) -> None:
        with self._lock:
            gone = [h for h in self._done_with if h.place is place]
            self._done_with = [h for h in self._done_with if h.place is not place]
        for held in gone:
            _end(held)

    def _look(self, place: Place) -> None:
        """Ask each sandbox here whether it is alive. A spare that isn't, or that is close to its end, is replaced; a
        task or a chat finds out by itself."""
        with self._lock:
            here = [h for h in self._held.values() if h.place is place]
        for held in here:
            if held.use != "ready" and not hasattr(held.box, "alive"):
                continue
            if not answers(held.box) or time.monotonic() >= held.ends:
                self.give_back(held, spare=True)

    def _try(self, place: Place) -> None:
        """A trial sandbox: when it starts and answers, the place is used again."""
        with self._lock:
            place.starting += 1
        try:
            trial = self._start(place, "ready")
        except SandboxError:
            with self._lock:
                place.leave_out()
            self._tell_out(place)
            return
        with self._lock:
            place.take_back()
            self._fit()
        _tell(Event(type="sandbox.taken_back", data={"place": place.name}))
        log.info("sandboxes start at %s again", place.name)
        with self._lock:
            extra = sum(p.ready + p.starting for p in self.places) > self.config.ready
        if extra:
            self.give_back(trial, spare=True)

    def _fill(self, place: Place, closing: threading.Event) -> None:
        """Start spares while there are too few and this is the place for them. Each has its own thread: a task that
        takes one must not wait for the next to be started."""
        while not closing.is_set():
            with self._lock:
                there = [p for p in self.places if not p.is_out and p.room > 0]
                enough = sum(p.ready + p.starting for p in self.places if not p.is_out) >= self.config.ready
                if enough or place not in there or place.starting >= MOST_STARTING \
                        or place.room - place.chats < max(p.room - p.chats for p in there):
                    return
                place.starting += 1
                starter = threading.Thread(target=self._start_spare, args=(place, closing), daemon=True)
                self._starters = [*(t for t in self._starters if t.is_alive()), starter]
                starter.start()

    def _start_spare(self, place: Place, closing: threading.Event) -> None:
        try:
            held = self._start(place, "ready")
        except SandboxError as exc:
            log.warning("no spare sandbox could be started at %s: %s", place.name, exc.message)
            return
        if closing.is_set():
            self.give_back(held, now=True)
        for other in self.places:
            other.wake.set()


def _tell(event: Event) -> None:
    """Tell those who subscribed, and not the person whose task happened to find it out."""
    Context().run(send, event)


def _end(held: Held) -> None:
    try:
        ended(held.box)
    except Exception:  # each provider has errors of its own for one that is gone already
        log.warning("a sandbox at %s could not be ended", held.place.name, exc_info=True)
