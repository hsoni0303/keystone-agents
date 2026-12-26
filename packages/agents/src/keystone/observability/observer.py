"""What `observability:` names, put to work on a Keystone."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from keystone.core.errors import KeystoneError, Location, Problem, require_extra
from keystone.core.plugins import build_impl
from keystone.core.project import settings_of
from keystone.observability.answers import Answers, noted_wrong
from keystone.observability.chores import DAILY, Chore
from keystone.observability.config import FeedbackConfig, ObservabilityConfig
from keystone.observability.grading import Grading, judges_of
from keystone.observability.langfuse import Langfuse
from keystone.observability.logs import Logs
from keystone.observability.masking import Masks, secrets_in, secrets_of_the_process
from keystone.observability.watching import Watch
from keystone.observability.work import Watcher

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.observability.metrics import Metrics

SERVICE = "observability"
EXTRA = "observability"
SCORES_EVERY = 10.0
log = logging.getLogger("keystone.observability")


class Observability:
    """Watches one Keystone's runs from now until `keystone.close()`.

        observed = Observability(keystone, ObservabilityConfig(traces={"endpoint": "http://localhost:4318"}))
    """

    def __init__(self, keystone: Keystone, config: ObservabilityConfig | None = None, *, watchers: tuple[Watcher, ...]
                 = ()) -> None:
        self.keystone = keystone
        self.config = config or _section(keystone)
        self.masks = Masks([*secrets_in(self.config), *_secrets_of(keystone), *secrets_of_the_process()])
        self.metrics: Metrics | None = None
        self.langfuse: Langfuse | None = None
        self.watchers = [*self._built(), *(build_impl(w) for w in self.config.watchers), *watchers]
        self.logs = Logs(self.config, self.masks, keystone.builder.root) if self.config.logs is not None else None
        if self.logs is not None:
            self.watchers.append(self.logs)
        self.answers = self._answers()
        self.grading = self._grading()
        self.watch = Watch(keystone, self.watchers)
        if self.answers is not None:
            self.watchers.append(self.answers)
            keystone.on_end.append(self.answers.keep)
            if self.config.feedback is not None and self.config.feedback.tell_agents:
                keystone.on_run.append(self.answers.tell)
                keystone.builder.notes.append(noted_wrong)
                keystone.builder.forget()
        keystone.services[SERVICE] = self
        keystone.on_close.append(self.sent)

    def _built(self) -> list[Watcher]:
        """The parts that are on, each with the packages it needs."""
        found: list[Watcher] = []
        langfuse = self.config.langfuse
        if self.config.traces is not None or langfuse is not None:
            require_extra("opentelemetry.sdk.trace", EXTRA)
            require_extra("opentelemetry.exporter.otlp.proto.http", EXTRA)
            from keystone.observability.traces import Traces

            found.append(traces := Traces(self.config, self.masks))
            if langfuse is not None:
                self.langfuse = Langfuse(langfuse, self.masks, environment=self.config.environment,
                                         is_traced=traces.is_traced)
        if self.config.metrics is not None:
            require_extra("prometheus_client", EXTRA)
            from keystone.observability.metrics import Metrics

            self.metrics = Metrics(self.config.metrics, self.keystone.models,
                                   self.keystone.data_tasks.state if self.keystone.features.sandbox else None)
            found.append(self.metrics)
        return found

    def _answers(self) -> Answers | None:
        """The book of answers, when somebody or something may say what they think of them."""
        if self.config.feedback is None and self.config.judges is None:
            return None
        days = self.config.feedback.keep_days if self.config.feedback else FeedbackConfig().keep_days
        read = self.config.judges.evidence_chars if self.config.judges else 0
        book = Answers(self.keystone, keep_days=days, evidence_chars=read)
        book.told = lambda answer, score: self.watch.pass_on("scored", answer, score)
        return book

    def _grading(self) -> Grading | None:
        if self.config.judges is None or self.answers is None:
            return None
        grading = Grading(self.keystone, self.config.judges, self.answers)
        self.answers.due = grading.due
        return grading

    async def grade(self) -> int:
        """Have the judges grade what is due; how many grades they gave."""
        if self.grading is None:
            return 0
        return await asyncio.create_task(self.grading.once(self.watch))  # a task: what it counts as ends with it

    def chores(self) -> list[Chore]:
        """What a server does beside its runs, for as long as it stands."""
        found = []
        if self.answers is not None:
            found.append(Chore("deleting old answers", DAILY, self.answers.tidy))
        if self.config.judges is not None and self.config.judges.in_server:
            found.append(Chore("grading answers", self.config.judges.every_seconds, self.grade))
        if self.langfuse is not None:
            found.append(Chore("sending scores to Langfuse", SCORES_EVERY, self.send_scores))
            found.append(Chore("deleting old traces in Langfuse", DAILY, self.langfuse.forget_old))
        return found

    async def send_scores(self) -> int:
        """Send Langfuse what people and judges said since the last time; how many scores."""
        return await self.langfuse.send_scores(self.answers) if self.langfuse is not None and self.answers else 0

    async def sent(self) -> None:
        """What is still held goes out."""
        for watcher in self.watchers:
            await watcher.close()
        try:
            await self.send_scores()
        except Exception as exc:
            log.warning("scores for Langfuse wait for the next time (%s)", type(exc).__name__)

    def leave(self) -> None:
        """Watch no longer, and give the process its own logging back."""
        self.watch.leave()
        if self.logs is not None:
            self.logs.leave()
        if self.answers is not None:
            self.keystone.on_end.remove(self.answers.keep)
            if self.answers.tell in self.keystone.on_run:
                self.keystone.on_run.remove(self.answers.tell)
                self.keystone.builder.notes.remove(noted_wrong)
            self.answers.leave()
        self.keystone.on_close.remove(self.sent)
        self.keystone.services.pop(SERVICE, None)


def _section(keystone: Keystone) -> ObservabilityConfig:
    return settings_of(ObservabilityConfig, SERVICE, keystone.project)[0]


def _secrets_of(keystone: Keystone) -> list[str]:
    project = keystone.project
    return [] if project is None else [
        *secrets_in(project.config), *secrets_in(project.sections), *secrets_in(project.agents)]


def observing(keystone: Keystone) -> ObservabilityConfig:
    """What is observed of `keystone` now; all of it is off when nothing is."""
    there = keystone.services.get(SERVICE)
    return there.config if isinstance(there, Observability) else ObservabilityConfig()


def observability_problems(keystone: Keystone) -> list[Problem]:
    """What is wrong with `observability:` in this project, without switching any of it on."""
    judges = _section(keystone).judges
    if judges is None:
        return []
    found, at = [], Location(path="observability.judges")
    try:
        judges_of(keystone, judges)
    except KeystoneError as exc:
        found.append(exc.as_problem().model_copy(update={"location": at}))
    if not judges.in_server and keystone.storage is None:
        found.append(Problem(code="observability.nowhere", location=at, fix="give the project a `storage:`", message=(
            "`judges.in_server` is false, and no other process reaches the answers in the server's own memory")))
    return found


def observe(keystone: Keystone) -> Observability | None:
    """Watch `keystone` as its project says; None when it says nothing. Once: a second call gives the same."""
    there = keystone.services.get(SERVICE)
    if there is None and keystone.project is not None and SERVICE in keystone.project.sections:
        there = Observability(keystone)
    return there
