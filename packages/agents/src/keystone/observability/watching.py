"""From a Keystone's runs, its events and LangChain's callbacks to `Work`: what began, inside what, how long it took and
how it ended. Nothing in the agents knows of it.

What stands in a work's `facts`: a run and an agent have their `spec` and, once ended, the `tokens` of their own model
calls (in, out, cached, stored, reasoning) and their `cost`, where a model has a price; a run also its `part` (how often
its person has answered it), and once ended `final` (its checked answer), `flags` (how many), `tokens_of_all` and
`cost_of_all` its agents; a model call `provider`, `tokens`, `cost`, `first` (seconds to its first token), `finish`; a
tool call its `tool_call_id`; a check its `attempt` and `problems` (the names of the checks that refused)."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from keystone.core.errors import told
from keystone.core.events import Event, subscribe
from keystone.core.run import RunContext
from keystone.core.state import ENTRY, FINAL, TRACE
from keystone.models import Price
from keystone.observability.callbacks import HANDLER, Calls
from keystone.observability.work import CANCELLED, FAILED, HERE, OK, REFUSED, Kind, Watcher, Work

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.agents.asking import Ending

log = logging.getLogger("keystone.observability")

STEPS = {"task.step_started": ("task.step", "code step"), "artifact.started": ("artifact.made", "make file")}
"""Events that begin a step inside a tool, with the one that ends it and what the step is called."""
ENDS_STEP = {end for end, _ in STEPS.values()}


class Watch:
    """Watches the runs of one Keystone for its `watchers`."""

    def __init__(self, keystone: Keystone, watchers: list[Watcher]) -> None:
        self.keystone = keystone
        self.watchers = watchers
        self._runs: dict[str, dict[str, Work]] = {}
        """What is open in each run that works here, by the run's id: first the run itself."""
        self._calls = Calls(self)
        self._lock = threading.Lock()
        keystone.on_run.append(self._run_begins)
        keystone.on_end.append(self._run_ends)
        self._unsubscribe: Callable[[], None] = subscribe(self._happened)
        HANDLER.set(self._calls)  # what is begun from here belongs to no run, and is counted all the same

    def leave(self) -> None:
        """Hear of nothing more."""
        self.watchers = []
        if HANDLER.get() is self._calls:
            HANDLER.set(None)
        self._unsubscribe()
        self.keystone.on_run.remove(self._run_begins)
        self.keystone.on_end.remove(self._run_ends)

    # runs

    async def _run_begins(self, ctx: RunContext) -> None:
        kept = ctx.services.setdefault(TRACE, None) or {"began": time.time(), "part": 0}
        ctx.services[TRACE] = kept
        entry = str(ctx.service(ENTRY) or self.keystone.agent().name)
        work = Work("run", entry, ctx, agent=entry, began=kept["began"], facts={
            "part": kept["part"], "spec": self._spec(ctx, entry)})
        with self._lock:
            self._runs[ctx.run_id] = {work.id: work}
        HANDLER.set(self._calls)
        HERE.set(work)
        self.pass_on("began", work)

    def _spec(self, ctx: RunContext, name: str) -> Any:
        team = ctx.service("team")
        return (team.agents if team is not None else self.keystone.agents).get(name)

    async def _run_ends(self, ctx: RunContext, ending: Ending) -> None:
        work = self._run(ctx.run_id)
        if work is None:
            return
        final = (ending.state.get(FINAL) if ending.how == "finished" else None) or {}
        work.facts |= {"final": final, "said": ctx.service("question"), "gave": final.get("text")}
        if ending.how == "finished":
            work.facts["flags"] = len(final.get("flags") or [])
        if ending.how == "waiting":
            ctx.services[TRACE] = {"began": time.time(), "part": work.facts["part"] + 1}
        if ending.error is not None:
            work.facts["code"] = told(ending.error)[0]
        self.end(work, OK if ending.how == "finished" else ending.how, ending.error)
        with self._lock:
            self._runs.pop(ctx.run_id, None)
        HERE.set(None)

    def _run(self, run_id: str | None) -> Work | None:
        with self._lock:
            return next(iter(self._runs.get(run_id or "", {}).values()), None)

    # what happens in them, and beside them

    def price_of(self, about: Mapping[str, Any]) -> Price | None:
        """What a million tokens of this model cost, unless nothing is counted here."""
        spending = self.keystone.spending
        return spending.price_of(about) if spending.on else None

    def count_beside(self, who: str) -> None:
        """What this task does from now on belongs to no run and counts as `who`'s."""
        HANDLER.set(self._calls)
        HERE.set(Work("step", who, agent=who))

    @contextmanager
    def calling(self, model: str, who: str) -> Iterator[None]:
        """A call to a model that LangChain doesn't make, as one that hears or speaks."""
        work = self.begin("model", model, agent=who)
        try:
            yield
        except BaseException as exc:
            stopped = isinstance(exc, asyncio.CancelledError | GeneratorExit)
            self.end(work, CANCELLED if stopped else FAILED, None if stopped else exc)
            raise
        self.end(work)

    def begin(self, kind: Kind, name: str, *, facts: dict[str, Any] | None = None, enter: bool = False,
              agent: str | None = None, call: str | None = None) -> Work:
        """Work that begins inside the one going on here. `enter`: what follows in this task is inside it."""
        here = HERE.get()
        if here is not None and here.ctx is not None and here.ctx.run_id not in self._runs:
            here = None  # the run is over, and this goes on beside it
        work = Work(kind, name, here.ctx if here else None, here, agent=agent or (here.agent if here else ""),
                    call=call if call is not None else (here.call if here else ""), facts=facts or {})
        if work.ctx is not None:
            with self._lock:
                self._runs.get(work.ctx.run_id, {})[work.id] = work
        if enter:
            HERE.set(work)
        self.pass_on("began", work)
        return work

    def end(self, work: Work, outcome: str = OK, error: BaseException | None = None) -> None:
        """It ended, and with it what was still open inside it: whoever stopped it said no more."""
        if work.ctx is not None:
            with self._lock:
                still = self._runs.get(work.ctx.run_id, {})
                left = [w for w in still.values() if w.within(work) and (
                    work.kind in ("run", "agent") or w.call == work.call)]  # a plan's step outlives its tool
                for one in (*left, work):
                    still.pop(one.id, None)
                if work.kind == "model":
                    _count(work)
            for one in reversed(left):
                self._ended(one, CANCELLED, None)
        self._ended(work, outcome, error)
        here = HERE.get()
        if here is not None and (here is work or here.within(work)):
            HERE.set(work.parent)

    def _ended(self, work: Work, outcome: str, error: BaseException | None) -> None:
        work.outcome, work.error = outcome, type(error).__name__ if error is not None else None
        work.seconds = work.elapsed()
        self.pass_on("ended", work)

    def _happened(self, event: Event) -> None:
        here = HERE.get()
        if here is None or here.ctx is None or here.ctx.run_id != event.run_id:
            here = self._run(event.run_id)  # said from outside the run's own task: a message to it, a stop
        if here is None or here.ctx is None or here.ctx.run_id not in self._runs:
            return
        self.pass_on("happened", event, here)
        data = event.data
        if event.type == "delegation.started":
            call = f"{event.call_id}.{data['call_id']}" if event.call_id else str(data["call_id"])
            self.begin("agent", data["member"], facts={
                "spec": self._spec(here.ctx, data["member"]), "said": data.get("need")}, enter=True,
                agent=data["member"], call=call)
        elif event.type == "delegation.finished":
            self._member_ends(here, event)
        elif event.type in STEPS:
            self.begin("step", STEPS[event.type][1], facts={"until": STEPS[event.type][0]}, enter=True)
        elif event.type in ENDS_STEP:
            step = _above(here, lambda w: w.kind == "step" and w.facts["until"] == event.type)
            if step is not None:
                self.end(step, OK if data.get("ok", True) else FAILED)
        elif event.type.endswith((".refused", ".accepted")):
            self._checked(event)

    def _member_ends(self, here: Work, event: Event) -> None:
        call = f"{event.call_id}.{event.data['call_id']}" if event.call_id else str(event.data["call_id"])
        work = _above(here, lambda w: w.kind == "agent" and w.call == call)
        if work is not None:
            self.end(work, OK if event.data["status"] == "done" else str(event.data["status"]))

    def _checked(self, event: Event) -> None:
        target, _, how = event.type.partition(".")
        data = event.data
        work = self.begin("check", target, facts={
            "attempt": data.get("attempt") or data.get("attempts"), "flags": len(data.get("flags") or []),
            "problems": sorted({str(p.get("check")) for p in data.get("problems") or []})})
        self.end(work, REFUSED if how == "refused" else OK)

    def pass_on(self, what: str, *about: Any) -> None:
        """Call this method of every watcher. None of them can break a run."""
        for watcher in self.watchers:
            try:
                getattr(watcher, what)(*about)
            except Exception:
                log.exception("a watcher (%s) failed", type(watcher).__name__)


def _count(model: Work) -> None:
    """A model call's tokens and cost, added to its agent's and to the whole run's."""
    agent, run = _above(model, lambda w: w.kind in ("agent", "run")), _above(model, lambda w: w.kind == "run")
    cost = model.facts.get("cost")
    for work, of in ((agent, ""), (run, "_of_all")):
        if work is not None:
            if cost is not None:
                work.facts[f"cost{of}"] = work.facts.get(f"cost{of}", 0.0) + cost
            so_far = work.facts.setdefault(f"tokens{of}", {})
            for what, many in (model.facts.get("tokens") or {}).items():
                so_far[what] = so_far.get(what, 0) + many


def _above(work: Work | None, wanted: Callable[[Work], bool]) -> Work | None:
    while work is not None and not wanted(work):
        work = work.parent
    return work
