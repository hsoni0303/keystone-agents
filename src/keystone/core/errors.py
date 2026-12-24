"""The error catalogue: every error keystone raises carries a stable code, a message, and where it can, a fix and
the place (file and line) it came from."""

from __future__ import annotations

import importlib
from types import ModuleType
from typing import Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["error", "warning"]


class Location(BaseModel):
    """Where a problem is: a file and line for config, a dotted path for an object."""

    model_config = ConfigDict(frozen=True)

    file: str | None = None
    line: int | None = None
    path: str | None = None

    def __str__(self) -> str:
        place = self.file or ""
        if self.line is not None:
            place = f"{place}:{self.line}" if place else f"line {self.line}"
        if self.path:
            place = f"{place} ({self.path})" if place else self.path
        return place


class Problem(BaseModel):
    """One thing wrong, reported with every other problem at once."""

    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    fix: str | None = None
    location: Location | None = None
    severity: Severity = "error"

    def __str__(self) -> str:
        where = f"{self.location}: " if self.location else ""
        fix = f"\n    fix: {self.fix}" if self.fix else ""
        return f"{where}[{self.code}] {self.message}{fix}"


def setting_problem(where: str, message: str, fix: str, severity: Severity = "error") -> Problem:
    """What is wrong with a setting. `where`: its path in keystone.yaml; section and setting name the kind of
    problem, as `brief.own` of `brief.own.weather`."""
    return Problem(code=".".join(where.split(".")[:2]), message=message, fix=fix, severity=severity,
                   location=Location(path=where))


class KeystoneError(Exception):
    """Base of every keystone error."""

    code = "keystone.error"

    def __init__(
        self,
        message: str,
        *,
        fix: str | None = None,
        location: Location | None = None,
        problems: list[Problem] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix
        self.location = location
        self.problems = problems or []

    @property
    def advice(self) -> str:
        """The error for the model: what is wrong and what to do."""
        return f"{self.message}. {self.fix or ''}".strip()

    @property
    def in_a_list(self) -> str:
        """The same as one of several, which the reader sets apart by their own marks."""
        return self.message + (f" ({self.fix})" if self.fix else "")

    def as_problem(self) -> Problem:
        return Problem(code=self.code, message=self.message, fix=self.fix, location=self.location)

    def __str__(self) -> str:
        if not self.problems:
            return str(self.as_problem())
        return self.message + "\n" + "\n".join(f"  - {p}" for p in self.problems)


class ConfigError(KeystoneError):
    code = "config.invalid"


class PluginError(KeystoneError):
    code = "plugin.invalid"


class NotFoundError(KeystoneError):
    code = "not_found"


class PermissionDeniedError(KeystoneError):
    code = "permission_denied"


class AnsweredError(KeystoneError):
    """An answer to a question that no longer waits: it was given already."""

    code = "question.answered"


class TooLongAgoError(KeystoneError):
    """A question that is changed goes on from the state before it, and that one is not kept any more."""

    code = "chat.too_long_ago"


class SeveralQuestionsError(KeystoneError):
    """One answer to a run that waits on several, without saying which it is for."""

    code = "question.which"


class FeatureOffError(KeystoneError):
    code = "feature.off"


class LimitExceededError(KeystoneError):
    code = "limit.exceeded"


class ResolutionError(KeystoneError):
    code = "reference.unresolved"


class ExtraMissingError(KeystoneError):
    code = "extra.missing"


def existing[T](found: T | None, what: str) -> T:
    """What was looked for; an error that names it when there is none."""
    if found is None:
        raise NotFoundError(f"no {what}")
    return found


def described(exc: BaseException) -> str:
    """A failure in a line: keystone's own errors speak for themselves, any other with its kind."""
    return str(exc) if isinstance(exc, KeystoneError) else f"{type(exc).__name__}: {exc}"


def told(exc: BaseException) -> tuple[str, str]:
    """A failed run as the person's app is told it: (code, words). An error that isn't keystone's own is logged and
    not shown: it may name addresses and paths of the machines behind."""
    if isinstance(exc, KeystoneError):
        return exc.code, exc.message + (f": {exc.fix}" if exc.fix else "")
    return "run.failed", f"the run failed ({type(exc).__name__}); the server's log says why"


def install(extra: str) -> str:
    """The command that installs an extra of keystone."""
    return f'pip install "keystone-agents[{extra}]"'


def require_extra(module: str, extra: str) -> ModuleType:
    """Import an optional dependency, or say which keystone extra installs it."""
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise ExtraMissingError(
            f"'{module}' is needed for this feature but is not installed",
            fix=install(extra),
        ) from exc
