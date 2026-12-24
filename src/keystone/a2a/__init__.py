"""keystone.a2a (extra `a2a`): agents talk to agents over the Agent2Agent protocol, both ways. A keystone agent is
served to others (`a2a.serve`; the routes are in `keystone.server.a2a`), and an agent elsewhere is a member of a team
here (`kind: remote`) or called from code (`RemoteAgent`)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from keystone.a2a.config import A2AConfig, Caller, CardSkill, ServedAgent

if TYPE_CHECKING:
    from keystone.a2a.client import RemoteAgent, Update

__all__ = ["A2AConfig", "Caller", "CardSkill", "RemoteAgent", "ServedAgent", "Update"]


def __getattr__(name: str) -> Any:
    """The client needs the extra; the settings do not."""
    if name in ("RemoteAgent", "Update"):
        from keystone.a2a import client

        return getattr(client, name)
    raise AttributeError(name)
