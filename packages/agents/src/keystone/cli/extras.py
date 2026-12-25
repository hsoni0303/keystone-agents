"""What the features a project switches on in its file still need to be installed. The tools of agents say theirs
themselves."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

from keystone.core.check import not_installed
from keystone.core.errors import Problem
from keystone.core.project import Project


class Need(NamedTuple):
    setting: str
    is_on: Callable[[Any], Any]
    """Whether its section, as it was read, switches it on."""
    modules: tuple[str, ...]
    extra: str
    every_question: bool = False
    """Without it no question is answered; else only this feature fails."""


NEEDS = (
    Need("storage.url", lambda s: s.url, ("psycopg", "psycopg_pool", "alembic"), "storage", every_question=True),
    Need("observability.traces", lambda s: s.traces, ("opentelemetry",), "observability", every_question=True),
    Need("observability.langfuse", lambda s: s.langfuse, ("opentelemetry",), "observability", every_question=True),
    Need("observability.metrics", lambda s: s.metrics, ("prometheus_client",), "observability", every_question=True),
    Need("mcp", bool, ("langchain_mcp_adapters",), "mcp"),
    Need("mcp", lambda s: any(server.sign_in for server in s.values()), ("cryptography",), "connectors"),
    Need("connectors", lambda s: s.providers, ("cryptography", "icalendar", "recurring_ical_events"), "connectors"),
    Need("voice", lambda s: s.stt or s.tts, ("babel", "num2words", "markdown_it"), "voice"),
    Need("chat_apps", lambda s: s.apps, ("markdown_it",), "chat-apps"),
)


def extra_problems(project: Project) -> list[Problem]:
    found: list[Problem] = []
    for need in NEEDS:
        section = project.sections.get(need.setting.partition(".")[0])
        if section is not None and need.is_on(section):
            found += not_installed(f"`{need.setting}` needs", need.extra, *need.modules,
                                   severity="error" if need.every_question else "warning",
                                   where=project.lines.locate(tuple(need.setting.split("."))))
    return found
