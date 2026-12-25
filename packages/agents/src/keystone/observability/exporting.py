"""Where spans go: OpenTelemetry's own machinery, one queue for each destination, each with or without content. Sending
is done by a thread of its own; a destination that doesn't answer costs a run nothing."""

from __future__ import annotations

import base64
import threading
from collections.abc import Sequence
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import Event, ReadableSpan, Tracer, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.id_generator import IdGenerator, RandomIdGenerator
from opentelemetry.sdk.trace.sampling import Decision, ParentBased, Sampler, TraceIdRatioBased

from keystone.__about__ import __version__
from keystone.core.errors import ConfigError
from keystone.core.plugins import build_impl
from keystone.observability.config import LangfuseConfig, ObservabilityConfig, TracesConfig

SCOPE = "keystone"
CONTENT = frozenset({"gen_ai.input.messages", "gen_ai.output.messages", "gen_ai.system_instructions",
                     "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "gen_ai.evaluation.explanation",
                     "exception.message"})
"""Attributes that hold somebody's words."""


class Exporting(SpanExporter):
    """An exporter that gets keystone's spans only, and without content where it is to have none."""

    def __init__(self, inner: SpanExporter, *, content: bool) -> None:
        self.inner = inner
        self.content = content

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        ours = [s for s in spans if s.instrumentation_scope is not None and s.instrumentation_scope.name == SCOPE]
        if not ours:
            return SpanExportResult.SUCCESS
        return self.inner.export(ours if self.content else [without_content(s) for s in ours])

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.inner.force_flush(timeout_millis)


def without_content(span: ReadableSpan) -> ReadableSpan:
    told = [span.attributes or {}, *(event.attributes or {} for event in span.events)]
    if all(CONTENT.isdisjoint(one) for one in told):
        return span
    kept, *of_events = ({name: value for name, value in one.items() if name not in CONTENT} for one in told)
    events = [Event(event.name, attributes, event.timestamp)
              for event, attributes in zip(span.events, of_events, strict=True)]
    return ReadableSpan(name=span.name, context=span.context, parent=span.parent, resource=span.resource,
                        attributes=kept, events=events, links=span.links, kind=span.kind, status=span.status,
                        start_time=span.start_time, end_time=span.end_time,
                        instrumentation_scope=span.instrumentation_scope)


class Ids(IdGenerator):
    """Random ids, except where the next one is said: a run's trace and spans have ids that follow from the run."""

    def __init__(self) -> None:
        self._random = RandomIdGenerator()
        self._next = threading.local()

    def next_are(self, trace_id: int | None, span_id: int | None) -> None:
        """For the next span begun in this thread. None: whatever comes."""
        self._next.trace, self._next.span = trace_id, span_id

    def generate_trace_id(self) -> int:
        return getattr(self._next, "trace", None) or self._random.generate_trace_id()

    def generate_span_id(self) -> int:
        return getattr(self._next, "span", None) or self._random.generate_span_id()


IDS = Ids()


def otlp(endpoint: str | None, headers: dict[str, str], timeout: float | None = None) -> SpanExporter:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    address = None if endpoint is None else endpoint.rstrip("/")
    if address is not None and not address.endswith("/v1/traces"):
        address += "/v1/traces"
    return OTLPSpanExporter(endpoint=address, headers=headers or None, timeout=timeout)


def basic(config: LangfuseConfig) -> str:
    pair = f"{config.public_key.get_secret_value()}:{config.secret_key.get_secret_value()}"
    return "Basic " + base64.b64encode(pair.encode()).decode()


def _exporters(config: ObservabilityConfig) -> list[Exporting]:
    found = []
    traces, langfuse = config.traces, config.langfuse
    if traces is not None and (traces.provider == "own" or traces.endpoint or traces.exporter):
        inner = build_impl(traces.exporter) if traces.exporter else otlp(
            traces.endpoint, {name: value.get_secret_value() for name, value in traces.headers.items()},
            traces.timeout)
        found.append(Exporting(inner, content=traces.content))
    if langfuse is not None:
        found.append(Exporting(otlp(f"{langfuse.host.rstrip('/')}/api/public/otel", {
            "Authorization": basic(langfuse), "x-langfuse-ingestion-version": "4"}, langfuse.timeout),
            content=langfuse.content))
    return found


def _app_provider() -> TracerProvider:
    given = trace.get_tracer_provider()
    if not isinstance(given, TracerProvider):
        raise ConfigError("observability.traces.provider is `app`, but this app has set up no OpenTelemetry provider",
                          fix="call opentelemetry.trace.set_tracer_provider first, or leave `provider` out")
    return given


def provider_of(config: ObservabilityConfig) -> TracerProvider:
    """The provider spans are made with, sending to every destination of `config`."""
    traces = config.traces or TracesConfig()
    if traces.provider == "app":
        provider = _app_provider()
    else:
        about: dict[str, Any] = {SERVICE_NAME: config.service_name, SERVICE_VERSION: __version__}
        if config.environment:
            about["deployment.environment.name"] = config.environment
        provider = TracerProvider(resource=Resource.create(about),
                                  sampler=ParentBased(TraceIdRatioBased(config.sample)))
    for exporter in _exporters(config):
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


def is_sampled(sampler: Sampler, trace_id: str) -> bool:
    """Whether the trace of this id is one of those that are sent."""
    return sampler.should_sample(None, int(trace_id, 16), SCOPE).decision is Decision.RECORD_AND_SAMPLE


def tracer_of(provider: TracerProvider) -> Tracer:
    """A tracer that takes its ids from `IDS`; those of the app's other tracers stay as they are."""
    tracer = provider.get_tracer(SCOPE, __version__)
    if not isinstance(tracer, Tracer):
        raise ConfigError("OpenTelemetry is switched off here (OTEL_SDK_DISABLED), and `observability.traces` is on")
    tracer.id_generator = IDS
    return tracer
