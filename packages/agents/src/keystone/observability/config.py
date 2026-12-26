"""The `observability:` section of keystone.yaml. Each part is off until it is named; `observability: {metrics: {}}` is
enough to switch one on."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field, SecretStr, model_validator

from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict

LogLevel = Literal["debug", "info", "warning", "error"]
PARTS = frozenset({"traces", "langfuse", "metrics", "logs", "feedback", "judges"})
SECONDS = [0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600]


class TracesConfig(Strict):
    """One trace for each run, sent to anything that takes OpenTelemetry's protocol (OTLP over HTTP)."""

    endpoint: str | None = Field(default=None, description=(
        "the collector's address, `http://host:4318` (default: what the OTEL_EXPORTER_OTLP_* variables say)"))
    headers: dict[str, SecretStr] = Field(default_factory=dict, description="sent along, a key for example")
    exporter: ImplSpec | None = Field(default=None, description=(
        "your own span exporter instead: `{impl: pkg:Exporter}`"))
    timeout: float | None = Field(default=None, gt=0, description=(
        "seconds for sending once, tries included (default: OTEL_EXPORTER_OTLP_TIMEOUT, else 10)"))
    provider: Literal["own", "app"] = Field(default="own", description=(
        "`app`: use the tracer provider your app has set up, and send where it sends"))
    content: bool = Field(default=False, description=(
        "send what was asked, read and answered too, not only names, times and counts"))


class LangfuseConfig(Strict):
    """Traces and scores to a Langfuse server."""

    host: str = Field(description="its address, `http://localhost:3000`")
    public_key: SecretStr = Field(description="env:LANGFUSE_PUBLIC_KEY")
    secret_key: SecretStr = Field(description="env:LANGFUSE_SECRET_KEY")
    content: bool = Field(default=False, description=(
        "send what was asked, read and answered, and the words beside a score"))
    keep_days: int | None = Field(default=None, ge=1, description=(
        "delete the traces of the keys' whole project there once they are older; with `environment`, those of it "
        "(default: they stay)"))
    timeout: float = Field(default=10, gt=0, description="seconds for one request")


class MetricsConfig(Strict):
    """`GET /metrics` for Prometheus."""

    token: SecretStr | None = Field(default=None, description=(
        "ask for it as a bearer token (default: anyone who reaches the address may read them)"))
    buckets: list[float] = Field(default_factory=lambda: list(SECONDS), description="the histograms' steps, in seconds")
    most_values: int = Field(default=100, ge=1, description=(
        "different values one label may have (tools, agents, workspaces); any more count as `other`"))


class LogsConfig(Strict):
    """One JSON object a line, for the whole process, each with the run, chat, agent and call it belongs to."""

    format: Literal["json", "text"] = Field(default="json", description="`text`: lines to read in a terminal")
    level: LogLevel | None = Field(default=None, description="what is written (default: KEYSTONE_LOG_LEVEL)")
    file: str | None = Field(default=None, description="write to this file, a new one each day (default: stderr)")
    keep_days: int = Field(default=14, ge=1, description="days of log files that are kept")


class FeedbackConfig(Strict):
    """Thumbs, notes and problem reports on answers."""

    readers: list[str] = Field(default_factory=list, description=(
        "roles that may read reported and badly rated answers of everybody (none: nobody may)"))
    keep_days: int = Field(default=90, ge=1, description="days an answer and its scores are kept")
    tell_agents: bool = Field(default=False, description=(
        "what a person writes against an answer goes along with their next question in that chat"))


class JudgesConfig(Strict):
    """Models that grade a share of the finished runs, away from them."""

    rules: list[str | ImplSpec] = Field(min_length=1, description=(
        "built-in ones by name (faithful, answers, in_scope, satisfied), files of your own, or `{impl: pkg:Judge}`"))
    sample: float = Field(default=0.25, ge=0, le=1, description="the share of runs each rule grades")
    model: str | None = Field(default=None, description="the model that judges (default: the default model)")
    at_once: int = Field(default=1, ge=1, description="runs graded at the same time")
    every_seconds: float = Field(default=30, gt=0, description="how often finished runs are looked for")
    in_server: bool = Field(default=True, description=(
        "the server grades beside its work; false: only `keystone judges` does, in a process of its own"))
    evidence_chars: int = Field(default=20_000, ge=0, description="how much of what a run read is kept for its judges")


class ObservabilityConfig(Strict):

    service_name: str = Field(default="keystone", description="what traces and logs call this app")
    environment: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,40}$", description=(
        "`production`, `test`: said on each trace, log and score"))
    sample: float = Field(default=1.0, ge=0, le=1, description="the share of runs that are traced")
    ids: Literal["hashed", "clear"] = Field(default="hashed", description=(
        "people and chats in traces and logs: a code that stays the same, or their ids as they are"))
    salt: SecretStr | None = Field(default=None, description=(
        "mixed into those codes, so that nobody can find a person by trying ids (env:NAME)"))
    content_chars: int = Field(default=8_000, ge=1, description="where content is sent: how much of one text")
    traces: TracesConfig | None = Field(default=None, description="traces to an OpenTelemetry collector")
    langfuse: LangfuseConfig | None = Field(default=None, description="traces and scores to Langfuse")
    metrics: MetricsConfig | None = Field(default=None, description="`GET /metrics` for Prometheus")
    logs: LogsConfig | None = Field(default=None, description="structured logs")
    feedback: FeedbackConfig | None = Field(default=None, description="thumbs, notes and problem reports on answers")
    judges: JudgesConfig | None = Field(default=None, description="models that grade a share of the runs")
    watchers: list[ImplSpec] = Field(default_factory=list, description=(
        "your own `Watcher`s: told of every run, agent, model call, tool call and check"))

    @model_validator(mode="before")
    @classmethod
    def _named_is_on(cls, given: Any) -> Any:
        """`metrics:` with nothing after it switches metrics on, and `metrics: false` leaves them off."""
        if not isinstance(given, Mapping):
            return given
        named: dict[str, Any] = {k: {} if v is None else None for k, v in given.items()
                                 if k in PARTS and (v is None or v is False)}
        return {**given, **named}

    @model_validator(mode="after")
    def _one_say_over_content(self) -> ObservabilityConfig:
        app = self.traces is not None and self.traces.provider == "app" and not self.traces.content
        if app and self.langfuse is not None and self.langfuse.content:
            raise ValueError("with `traces.provider: app` content for Langfuse would reach the app's own exporters "
                             "too: switch `traces.content` on as well, or leave `langfuse.content` off")
        return self
