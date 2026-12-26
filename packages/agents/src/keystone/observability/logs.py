"""Structured logs: one object a line for everything the process logs, each bound to the run, chat, agent and call it
was written in, and a line of keystone's own for each run, model call, tool call, refusal and request. Never what was
asked or answered; secrets are taken out of every line."""

from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from keystone.core.answers import AnswerRecord, Score
from keystone.core.settings import RuntimeSettings
from keystone.observability.config import LogsConfig, ObservabilityConfig
from keystone.observability.masking import Masks
from keystone.observability.naming import Naming
from keystone.observability.work import FAILED, HERE, REFUSED, Requested, Watcher, Work, trace_id_of

log = logging.getLogger("keystone.work")
FIELDS = "keystone_fields"
"""Where a record carries more than its message: `log.info("…", extra={FIELDS: {...}})`."""
TELL_ALL = {"httpx": logging.WARNING, "httpx2": logging.WARNING, "urllib3": logging.INFO, "mcp": logging.INFO,
            "anthropic": logging.INFO, "openai": logging.INFO, "groq": logging.INFO}
"""Libraries that log, below this level, each address they ask with the words that are searched for there, or whole
messages. A level the app has set itself stays."""
SAID = {"run": "run ended", "agent": "member ended", "model": "model called", "tool": "tool called",
        "step": "step ended", "check": "draft checked"}


class Lines(logging.Formatter):
    """A record as one line."""

    def __init__(self, config: LogsConfig, naming: Naming, masks: Masks, about: dict[str, Any]) -> None:
        super().__init__()
        self._json = config.format == "json"
        self._naming, self._masks, self._about = naming, masks, about

    def format(self, record: logging.LogRecord) -> str:
        where = self._where(getattr(record, "keystone_here", None) or HERE.get())
        more = self._masks.all_of(getattr(record, FIELDS, None) or {})
        message = self._masks.text(record.getMessage())
        broke = self._masks.text(self.formatException(record.exc_info)) if record.exc_info else None
        if self._json:
            told = {"time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
                    "level": record.levelname.lower(), "logger": record.name, "message": message} | (
                self._about | where | more | ({"exception": broke} if broke else {}))
            return json.dumps(told, ensure_ascii=False, default=str)
        told = " ".join(f"{name}={value}" for name, value in (where | more).items())
        line = f"{datetime.fromtimestamp(record.created):%H:%M:%S} {record.levelname:7} {record.name}: {message}"
        return line + (f"  {told}" if told else "") + (f"\n{broke}" if broke else "")

    def _where(self, here: Work | None) -> dict[str, Any]:
        if here is None or here.ctx is None:
            return {}
        found = {"run": here.ctx.run_id, "chat": self._naming.chat(here.ctx), "user": self._naming.person(here.ctx),
                 "agent": here.agent, "call": here.call, "trace_id": trace_id_of(here.ctx.run_id)}
        return {name: value for name, value in found.items() if value}


class Logs(Watcher):
    """Takes over the process's logging from now until `leave`."""

    def __init__(self, config: ObservabilityConfig, masks: Masks, root: Path) -> None:
        settings = config.logs or LogsConfig()
        about = {"service": config.service_name} | ({"environment": config.environment} if config.environment else {})
        self.handler = _handler(settings, root)
        self.handler.setFormatter(Lines(settings, Naming(config), masks, about))
        top = logging.getLogger()
        self._before = (top.level, [h for h in top.handlers if type(h) is logging.StreamHandler])
        for console in self._before[1]:
            top.removeHandler(console)  # or every line would be there twice
        top.addHandler(self.handler)
        top.setLevel((settings.level or RuntimeSettings().log_level).upper())
        self._quieted = [one for name in TELL_ALL if (one := logging.getLogger(name)).level == logging.NOTSET]
        for one in self._quieted:
            one.setLevel(TELL_ALL[one.name])

    def leave(self) -> None:
        top = logging.getLogger()
        top.removeHandler(self.handler)
        self.handler.close()
        for console in self._before[1]:
            top.addHandler(console)
        top.setLevel(self._before[0])
        for one in self._quieted:
            one.setLevel(logging.NOTSET)

    def began(self, work: Work) -> None:
        if work.kind == "run":
            _write(logging.INFO, "run began", work, {"part": work.facts["part"]} if work.facts["part"] else {})

    def ended(self, work: Work) -> None:
        facts = work.facts
        whole = "_of_all" if work.kind == "run" else ""
        about = {"kind": work.kind, "name": work.name, "outcome": work.outcome, "ms": round(work.seconds * 1000),
                 "error": work.error, "code": facts.get("code"), "flags": facts.get("flags"),
                 "problems": facts.get("problems"), "attempt": facts.get("attempt"),
                 "tokens": facts.get(f"tokens{whole}"), "cost": facts.get(f"cost{whole}")}
        level = logging.WARNING if work.outcome in (FAILED, REFUSED) else logging.INFO
        _write(level, SAID[work.kind], work, {name: value for name, value in about.items() if value})

    def scored(self, answer: AnswerRecord, score: Score) -> None:
        log.info("answer scored", extra={FIELDS: {
            "run": answer.run_id, "agent": answer.agent, "trace_id": answer.trace_id, "score": score.name,
            "value": score.value, "source": score.source, "withdrawn": score.withdrawn}})

    def requested(self, request: Requested) -> None:
        level = logging.ERROR if request.status >= 500 else logging.INFO
        log.log(level, "request answered", extra={FIELDS: {
            "method": request.method, "route": request.route, "status": request.status,
            "ms": round(request.seconds * 1000)}})


def _write(level: int, message: str, work: Work, about: dict[str, Any]) -> None:
    log.log(level, message, extra={FIELDS: about, "keystone_here": work})


def _handler(config: LogsConfig, root: Path) -> logging.Handler:
    if config.file is None:
        return logging.StreamHandler()
    file = root / config.file
    file.parent.mkdir(parents=True, exist_ok=True)
    return logging.handlers.TimedRotatingFileHandler(file, when="midnight", utc=True, backupCount=config.keep_days,
                                                     encoding="utf-8")
