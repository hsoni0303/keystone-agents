"""One trace for each run, after OpenTelemetry's conventions for generative AI
(github.com/open-telemetry/semantic-conventions-genai, 0.1.0): `invoke_agent` for the agent that was asked and each
member it asked, `chat` for a model call, `execute_tool` for a tool call. Steps and checks have spans of keystone's own
(`keystone.*`), for which there is no convention.

A run that its person answers goes on in the same trace, under the span it began with. One that another server takes
over goes on in the same span: this server never sends it, the other one does, with the ids that follow from the run."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Link, Span, SpanContext, SpanKind, StatusCode, TraceFlags

from keystone.core.answers import AnswerRecord, Score
from keystone.core.events import Event
from keystone.core.specdoc import spec_hash
from keystone.observability.config import ObservabilityConfig
from keystone.observability.content import Contents
from keystone.observability.exporting import IDS, is_sampled, provider_of, tracer_of
from keystone.observability.masking import Masks
from keystone.observability.naming import Naming
from keystone.observability.work import FAILED, Watcher, Work, span_id_of, trace_id_of

SPAN = "span"
OPERATIONS = {"run": "invoke_agent", "agent": "invoke_agent", "model": "chat", "tool": "execute_tool"}
OWN = {"step": "keystone.step", "check": "keystone.check"}
SAID_BY_SPANS = ("agent.", "delegation.", "answer.refused", "answer.accepted", "report.", "task.step",
                 "artifact.started")
"""Events that say what a span says already."""
PLAIN_WORDS = frozenset({"member", "kind", "status", "state", "part", "tool", "target", "to", "place", "why"})
"""Texts of an event that name something of the app. Any other may be somebody's words."""


class Traces(Watcher):
    def __init__(self, config: ObservabilityConfig, masks: Masks, provider: TracerProvider | None = None) -> None:
        self.provider = provider or provider_of(config)
        self.tracer = tracer_of(self.provider)
        self.naming = Naming(config)
        self.contents = Contents(masks, config.content_chars)
        traces, langfuse = config.traces, config.langfuse
        self.with_content = any(to is not None and to.content for to in (traces, langfuse))

    def began(self, work: Work) -> None:
        if work.ctx is None:
            return  # no run, no story: metrics count it
        attributes: dict[str, Any] = {"user.id": self.naming.person(work.ctx),
                                      "gen_ai.conversation.id": self.naming.chat(work.ctx)}
        kind = SpanKind.CLIENT if work.kind == "model" else SpanKind.INTERNAL
        name = f"{OPERATIONS.get(work.kind) or OWN[work.kind]} {work.name}"
        attributes |= _about(work)
        if work.kind == "run":
            span = self._part(work, name, attributes)
        else:
            above = self._span(work.parent)
            if above is None:
                return
            span = self.tracer.start_span(name, trace.set_span_in_context(above), kind, attributes)
        work.marks[SPAN] = span
        if work.kind in ("run", "agent", "tool", "step"):
            work.marks["around"] = trace.get_current_span()
            otel_context.attach(trace.set_span_in_context(span))

    def _part(self, work: Work, name: str, attributes: dict[str, Any]) -> Span:
        """The span of a run, or of what came of it once its person answered."""
        assert work.ctx is not None
        run_id, part = work.ctx.run_id, work.facts["part"]
        trace_id = int(trace_id_of(run_id), 16)
        around = trace.get_current_span().get_span_context()
        links = [Link(around)] if around.is_valid and around.trace_id != trace_id else []
        within = otel_context.Context()
        if part:
            within = self._inside(run_id)
            attributes["keystone.run.part"] = part
        IDS.next_are(trace_id, int(span_id_of(run_id, part), 16))
        try:
            return self.tracer.start_span(name, within, SpanKind.INTERNAL, attributes, links,
                                          start_time=int(work.began * 1e9))
        finally:
            IDS.next_are(None, None)

    def ended(self, work: Work) -> None:
        span = self._span(work, itself=True)
        if span is None:
            return
        if work.kind in ("run", "agent", "tool", "step") and trace.get_current_span() is span:
            otel_context.attach(trace.set_span_in_context(work.marks.pop("around")))
        if work.outcome == "handed_over" and work.kind == "run":
            return
        span.set_attributes(_came_of(work))
        if work.outcome == FAILED:
            span.set_status(StatusCode.ERROR)
        if self.with_content and span.is_recording() and work.ctx is not None and not work.ctx.incognito:
            span.set_attributes(self._content(work))
        span.end()

    def happened(self, event: Event, here: Work) -> None:
        span = self._span(here)
        if span is not None and not event.type.startswith(SAID_BY_SPANS):
            span.add_event(f"keystone.{event.type}", _harmless(event.data))

    def scored(self, answer: AnswerRecord, score: Score) -> None:
        """A score belongs to a run that ended before: it is a span of its own in that run's trace."""
        if score.withdrawn:
            return
        about: dict[str, Any] = {"gen_ai.evaluation.name": score.name, "gen_ai.evaluation.score.value": score.value,
                                 "gen_ai.evaluation.score.label": "pass" if score.good else "fail"}
        with_words = self.with_content and not answer.incognito and score.comment
        span = self.tracer.start_span(f"evaluate {score.name}", self._inside(answer.run_id), attributes=about | {
            "gen_ai.agent.name": answer.agent, "keystone.score.source": score.source})
        span.add_event("gen_ai.evaluation.result", about | (
            {"gen_ai.evaluation.explanation": self.contents.text(score.comment)} if with_words else {}))
        span.end()

    def is_traced(self, trace_id: str) -> bool:
        return is_sampled(self.tracer.sampler, trace_id)

    def _inside(self, run_id: str) -> otel_context.Context:
        """Under the span a run began with, whichever server had it."""
        trace_id = trace_id_of(run_id)
        flags = TraceFlags.SAMPLED if self.is_traced(trace_id) else TraceFlags.DEFAULT
        first = SpanContext(int(trace_id, 16), int(span_id_of(run_id, 0), 16), is_remote=True,
                            trace_flags=TraceFlags(flags))
        return trace.set_span_in_context(trace.NonRecordingSpan(first), otel_context.Context())

    async def close(self) -> None:
        await asyncio.to_thread(self.provider.force_flush)

    @staticmethod
    def _span(work: Work | None, *, itself: bool = False) -> Span | None:
        """The work's span, or that of what it is inside."""
        while work is not None and SPAN not in work.marks and not itself:
            work = work.parent
        return work.marks.get(SPAN) if work is not None else None

    def _content(self, work: Work) -> Mapping[str, str]:
        assert work.ctx is not None
        contents, said, gave = self.contents, work.facts.get("said"), work.facts.get("gave")
        found: dict[str, str | None] = {}
        if work.kind in ("run", "agent"):
            found = {"gen_ai.input.messages": contents.said("user", said) if said else None,
                     "gen_ai.output.messages": contents.said("assistant", gave) if gave else None}
        elif work.kind == "model":
            found = {"gen_ai.system_instructions": contents.instructions(said or []),
                     "gen_ai.input.messages": contents.messages(said or []),
                     "gen_ai.output.messages": contents.messages([gave]) if gave is not None else None}
        elif work.kind == "tool":
            found = {"gen_ai.tool.call.arguments": contents.text(said) if said else None,
                     "gen_ai.tool.call.result": contents.result(gave) if gave is not None else None}
        return {name: value for name, value in found.items() if value is not None}


def _about(work: Work) -> dict[str, Any]:
    """What is known of it as it begins."""
    facts, spec = work.facts, work.facts.get("spec")
    about: dict[str, Any] = {"gen_ai.agent.name": work.agent}
    if work.kind in OPERATIONS:
        about["gen_ai.operation.name"] = OPERATIONS[work.kind]
    if work.kind == "run" and not facts["part"]:
        about["keystone.run.first"] = True
    if spec is not None:
        about |= {"gen_ai.agent.description": spec.description, "gen_ai.agent.version": spec_hash(spec)}
    if work.kind == "run" and work.ctx is not None:
        about |= {"keystone.run.id": work.ctx.run_id, "keystone.workspace": work.ctx.principal.workspace,
                  "keystone.channel": work.ctx.principal.channel, "keystone.unattended": work.ctx.alone}
    if work.kind == "agent":
        about["keystone.call.id"] = work.call
    if work.kind == "model":
        about |= {"gen_ai.provider.name": facts.get("provider"), "gen_ai.request.model": work.name,
                  "gen_ai.request.temperature": facts.get("temperature"),
                  "gen_ai.request.max_tokens": facts.get("max_tokens")}
    if work.kind == "tool":
        about |= {"gen_ai.tool.name": work.name, "gen_ai.tool.type": "function",
                  "gen_ai.tool.call.id": facts["tool_call_id"]}
    return {name: value for name, value in about.items() if value not in (None, "")}


def _came_of(work: Work) -> dict[str, Any]:
    """What is known of it as it ends."""
    facts = work.facts
    tokens, finish = facts.get("tokens") or {}, facts.get("finish")
    error = work.error or ("_OTHER" if work.outcome == FAILED else None)
    # `gen_ai.usage.cost` is the one name that is not in the conventions: Langfuse reads a model call's cost from it
    found = {"keystone.outcome": work.outcome, "error.type": error, "keystone.error.code": facts.get("code"),
             "gen_ai.usage.input_tokens": tokens.get("in"), "gen_ai.usage.output_tokens": tokens.get("out"),
             "gen_ai.usage.cache_read.input_tokens": tokens.get("cached") or None,
             "gen_ai.usage.cache_write.input_tokens": tokens.get("stored") or None,
             "gen_ai.usage.reasoning.output_tokens": tokens.get("reasoning") or None,
             "gen_ai.usage.cost": facts.get("cost") if work.kind == "model" else None,
             "keystone.cost": facts.get("cost_of_all"),
             "gen_ai.response.model": facts.get("answered_by"), "gen_ai.response.id": facts.get("response_id"),
             "gen_ai.response.finish_reasons": [finish] if finish else None,
             "gen_ai.response.time_to_first_chunk": facts.get("first"),
             "keystone.attempt": facts.get("attempt"), "keystone.problems": facts.get("problems") or None,
             "keystone.flags": facts.get("flags")}
    return {name: value for name, value in found.items() if value is not None}


def _harmless(data: Mapping[str, Any]) -> dict[str, Any]:
    """An event's numbers and names, without what somebody wrote."""
    return {name: value for name, value in data.items()
            if isinstance(value, bool | int | float) or (name in PLAIN_WORDS and isinstance(value, str))}
