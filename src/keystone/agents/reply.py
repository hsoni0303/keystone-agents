"""What a question comes back with."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Reply:
    """What a question came back with. `waiting` holds the question or approval the run is paused on."""

    text: str
    thread_id: str
    run_id: str
    final: dict[str, Any] | None = None
    interrupts: dict[str, Any] = field(default_factory=dict)
    """What the run waits on, by interrupt id. With several, resume with `{id: answer}`."""
    unread: list[str] = field(default_factory=list)
    """Messages sent while it worked (`steer`) that came too late to be read: ask them again if they still matter."""
    spent: dict[str, Any] = field(default_factory=dict)
    """The tokens it used, its whole team's, and their cost where their models have prices (`run.spent`)."""

    @property
    def waiting(self) -> list[Any]:
        return list(self.interrupts.values())

    @property
    def flags(self) -> list[str]:
        """What a check found and the agent didn't put right."""
        return list((self.final or {}).get("flags") or [])

    @property
    def doubts(self) -> list[str]:
        """What is doubtful about the answer, for its reader; `flags` says it for a developer."""
        final = self.final or {}
        return list(final.get("doubts", final.get("flags")) or [])

    @property
    def data(self) -> dict[str, Any]:
        return dict((self.final or {}).get("data") or {})

    @property
    def figures(self) -> dict[str, str]:
        return dict((self.final or {}).get("figures") or {})

    @property
    def artifacts(self) -> list[dict[str, Any]]:
        """The files made: each with its `id`, `kind`, `title` and `files`. `Keystone.file` gives their paths."""
        return list(self.data.get("artifacts") or [])

    @property
    def requests(self) -> list[dict[str, Any]]:
        """The requests drafted: each with its `id`, `kind` and `title`. `Keystone.requests` has them whole."""
        return list(self.data.get("requests") or [])

    @property
    def is_waiting(self) -> bool:
        return bool(self.interrupts)
