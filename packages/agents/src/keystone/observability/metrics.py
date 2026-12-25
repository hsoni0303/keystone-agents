"""Numbers for Prometheus. Each label has few values: names of agents, models, tools and checks, and how something
ended; never a person, a chat or a run. Past `metrics.most_values` new values count as `other`."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from http import HTTPMethod
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, ProcessCollector
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.exposition import choose_encoder
from prometheus_client.registry import Collector

from keystone.core.answers import AnswerRecord, Score
from keystone.core.events import EVENT_TYPES, Event
from keystone.observability.config import MetricsConfig
from keystone.observability.work import OK, REFUSED, Requested, Watcher, Work
from keystone.sandbox import SandboxState

OTHER = "other"
NOT_COUNTED = "handed_over"
"""The server that takes such a run over counts it."""


class Metrics(Watcher, Collector):
    def __init__(self, config: MetricsConfig, models: Any = None, sandboxes: Callable[[], SandboxState] | None = None
                 ) -> None:
        self.config = config
        self.registry = CollectorRegistry()
        self._seen: dict[str, set[str]] = {}
        ProcessCollector(registry=self.registry)
        self.registry.register(_Queues(models))
        if sandboxes is not None:
            self.registry.register(_Sandboxes(sandboxes))
        count, times = self._count, self._times
        self.runs = count("runs", "Questions answered or given up", "workspace", "agent", "outcome")
        self.run_seconds = times("run_seconds", "From the question to its end", "agent", "outcome")
        self.running = Gauge("keystone_runs_running", "Runs that work now", registry=self.registry)
        self.members = count("agent_calls", "Questions one agent put to another", "agent", "outcome")
        self.member_seconds = times("agent_call_seconds", "How long a member worked", "agent")
        self.calls = count("model_calls", "Calls to a model", "model", "agent", "outcome")
        self.call_seconds = times("model_call_seconds", "How long a call to a model took", "model")
        self.first_token = times("model_first_token_seconds", "Until a streamed answer began", "model")
        self.tokens = count("model_tokens", "Tokens read (`in`; `cached` and `stored` among them) and written (`out`; "
                                            "`reasoning` among them)", "model", "agent", "direction")
        self.cost = count("model_cost", "What calls cost by their model's `price`, in the project's currency",
                          "model", "agent")
        self.waited = times("model_wait_seconds", "Waits for a turn at the model server that were long enough to tell",
                            "agent")
        self.tools = count("tool_calls", "Tool calls", "tool", "agent", "outcome")
        self.tool_seconds = times("tool_call_seconds", "How long a tool worked", "tool")
        self.refusals = count("check_refusals", "Drafts a check refused", "check", "target")
        self.flagged = count("answers_flagged", "Answers that went out with a warning", "agent")
        self.cleared = count("context_tokens_cleared", "Tokens of old results taken out of prompts", "agent")
        self.errors = count("run_errors", "Failed runs by the code their person was given", "code")
        self.events = count("events", "What happened in runs, by keystone's event types", "type")
        self.scores = count("scores", "Scores of answers, from people and judges", "name", "source", "agent", "good")
        self.requests = count("http_requests", "Requests answered", "method", "route", "status")
        self.request_seconds = times("http_request_seconds", "Until a request was answered to its end", "method",
                                     "route")

    def _count(self, name: str, what: str, *labels: str) -> Counter:
        return Counter(f"keystone_{name}", what, labels, registry=self.registry)

    def _times(self, name: str, what: str, *labels: str) -> Histogram:
        return Histogram(f"keystone_{name}", what, labels, registry=self.registry, buckets=self.config.buckets)

    def among(self, label: str, value: str) -> str:
        """The value, or `other` when this label has as many as it may."""
        seen = self._seen.setdefault(label, set())
        if value in seen or len(seen) < self.config.most_values:
            seen.add(value)
            return value
        return OTHER

    def began(self, work: Work) -> None:
        if work.kind == "run":
            self.running.inc()

    def ended(self, work: Work) -> None:
        agent, trace = self.among("agent", work.agent or "none"), _exemplar(work)
        if work.kind == "run":
            self._run(work, agent, trace)
        elif work.kind == "agent":
            self.members.labels(agent, work.outcome).inc()
            self.member_seconds.labels(agent).observe(work.seconds, trace)
        elif work.kind == "model":
            self._model(work, agent, trace)
        elif work.kind == "tool":
            tool = self.among("tool", work.name)
            self.tools.labels(tool, agent, work.outcome).inc()
            self.tool_seconds.labels(tool).observe(work.seconds, trace)
        elif work.kind == "check" and work.outcome == REFUSED:
            for check in work.facts["problems"]:
                self.refusals.labels(self.among("check", check), work.name).inc()

    def _run(self, work: Work, agent: str, trace: dict[str, str] | None) -> None:
        self.running.dec()
        if work.outcome == NOT_COUNTED or work.ctx is None:
            return
        self.runs.labels(self.among("workspace", work.ctx.principal.workspace), agent, work.outcome).inc()
        self.run_seconds.labels(agent, work.outcome).observe(work.seconds, trace)
        if work.facts.get("flags"):
            self.flagged.labels(agent).inc()
        if code := work.facts.get("code"):
            self.errors.labels(self.among("code", code)).inc()

    def _model(self, work: Work, agent: str, trace: dict[str, str] | None) -> None:
        model = self.among("model", work.name)
        self.calls.labels(model, agent, work.outcome).inc()
        if work.outcome == OK:
            self.call_seconds.labels(model).observe(work.seconds, trace)
            if first := work.facts.get("first"):
                self.first_token.labels(model).observe(first, trace)
        for direction, many in (work.facts.get("tokens") or {}).items():
            if many:
                self.tokens.labels(model, agent, direction).inc(many)
        if cost := work.facts.get("cost"):
            self.cost.labels(model, agent).inc(cost)

    def happened(self, event: Event, here: Work) -> None:
        self.events.labels(event.type if event.type in EVENT_TYPES else OTHER).inc()
        agent = self.among("agent", here.agent)
        if event.type == "model.waited":
            self.waited.labels(agent).observe(event.data["seconds"])
        elif event.type == "context.cleared":
            self.cleared.labels(agent).inc(max(0, event.data["tokens_before"] - event.data["tokens_after"]))

    def scored(self, answer: AnswerRecord, score: Score) -> None:
        if not score.withdrawn:
            self.scores.labels(self.among("score", score.name), score.source, self.among("agent", answer.agent),
                               "yes" if score.good else "no").inc()

    def requested(self, request: Requested) -> None:
        method = request.method if request.method in HTTPMethod else OTHER
        self.requests.labels(method, request.route, str(request.status)).inc()
        self.request_seconds.labels(method, request.route).observe(request.seconds)

    def page(self, accept: str = "") -> tuple[bytes, str]:
        """All of it now, in the form the scraper asks for, and that form's content type."""
        write, kind = choose_encoder(accept)
        return write(self), kind

    def collect(self) -> Iterator[Metric]:
        """The numbers without when each was first counted: that would double the series and nobody asks for it."""
        for family in self.registry.collect():
            family.samples = [s for s in family.samples if not s.name.endswith("_created")]
            yield family


class _Queues(Collector):
    """The queue of each model server, read when somebody asks."""

    def __init__(self, models: Any) -> None:
        self._models = models

    def collect(self) -> Iterator[GaugeMetricFamily]:
        servers: dict[int, tuple[Any, list[str]]] = {}
        for name in self._models.names() if hasattr(self._models, "queue") else []:
            if (queue := self._models.queue(name)) is not None:
                servers.setdefault(id(queue), (queue, []))[1].append(name)
        for what, about in (("running", "Calls in flight to a model server"),
                            ("waiting", "Calls that wait for their turn there"),
                            ("capacity", "How many it is given at once")):
            family = GaugeMetricFamily(f"keystone_model_queue_{what}", about, labels=["models"])
            for queue, names in servers.values():
                family.add_metric([",".join(names)], getattr(queue, what))
            yield family


class _Sandboxes(Collector):
    """The sandboxes of this server, read when somebody asks."""

    def __init__(self, state: Callable[[], SandboxState]) -> None:
        self._state = state

    def collect(self) -> Iterator[Metric]:
        now = self._state()
        there = GaugeMetricFamily("keystone_sandboxes", "Sandboxes there are: `ready` for a task, `running` one, or a "
                                                        "chat's own (`chats`)", labels=["place", "use"])
        out = GaugeMetricFamily("keystone_sandbox_place_left_out", "1 while a place is not used, since sandboxes fail "
                                                                   "to start there", labels=["place"])
        for place in now.places:
            for use in ("ready", "running", "chats"):
                there.add_metric([place.name, use], getattr(place, use))
            out.add_metric([place.name], float(place.out_for is not None))
        moved = CounterMetricFamily("keystone_sandbox_moves", "Tasks and chats that went on in another sandbox, by why",
                                    labels=["why"])
        for why, times in now.moved.items():
            moved.add_metric([why], times)
        yield from (there, out, moved)
        yield GaugeMetricFamily("keystone_sandbox_tasks_waiting", "Tasks that wait for a sandbox", now.waiting)
        yield CounterMetricFamily("keystone_sandbox_failed_starts", "Sandboxes that did not start or never answered",
                                  now.failed)


def _exemplar(work: Work) -> dict[str, str] | None:
    """The trace of this very work, for a scraper that takes exemplars: from a slow bar to why it was slow."""
    span = work.marks.get("span")
    about = span.get_span_context() if span is not None else None
    return {"trace_id": f"{about.trace_id:032x}"} if about is not None and about.trace_flags.sampled else None
