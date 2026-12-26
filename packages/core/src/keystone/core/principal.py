"""The principal: who is asking. Built by the server's auth provider and carried in the run context; never set by a
model (G14)."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from keystone.core.http import bearer

Effort = Literal["low", "medium", "high"]
HASHED = 32
"""Characters of a person's hashed id."""
USER_HEADER, ROLES_HEADER = "x-keystone-user", "x-keystone-roles"
"""How a caller says who they are to a server for development, which believes them."""


DEFAULT_WORKSPACE = "default"


class Principal(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: str
    name: str | None = None
    """How colleagues read them; None: their user id."""
    workspace: str = DEFAULT_WORKSPACE
    scopes: frozenset[str] = Field(default_factory=frozenset)
    roles: frozenset[str] = Field(default_factory=frozenset)
    token: SecretStr | None = None
    channel: str = "chat"
    effort: Effort | None = None
    timezone: str | None = None

    def hashed_id(self, salt: str = "") -> str:
        """A stable, non-reversible id: what is somebody's is kept under it, and logs and traces name it. A list goes
        in, so that no two people come out the same whatever stands in their names."""
        who = json.dumps([salt, self.workspace, self.user_id])
        return hashlib.sha256(who.encode()).hexdigest()[:HASHED]

    def bearer(self) -> dict[str, str]:
        """The person's own token as an Authorization header, or nothing."""
        return bearer(self.token)


class Owned(BaseModel):
    """A record that is one person's alone."""

    model_config = ConfigDict(frozen=True)

    id: str
    owner: str
    """The person's hashed id."""


def kept_person(person: Principal) -> dict[str, Any]:
    """The person as they are written down: without their token, but with whether they had one."""
    return {"person": person.model_dump(mode="json", exclude={"token"}), "had_token": person.token is not None}


def person_of(kept: dict[str, Any]) -> Principal | None:
    """The person as they were written down; None when they had a token, which was not kept."""
    return None if kept["had_token"] else Principal.model_validate(kept["person"])


ANONYMOUS = Principal(user_id="anonymous")
_KEY = re.compile(rf"([0-9a-f]{{{HASHED}}})\.")


def thread_key(principal: Principal, thread_id: str) -> str:
    """The thread as stored: under the person's hashed id, so nobody reaches another person's thread by its id."""
    return f"{principal.hashed_id()}.{thread_id}"


def public_thread(thread: str) -> str:
    """The thread as its person's app knows it."""
    return thread.split(".", 1)[1] if owner_of(thread) else thread


def owner_of(thread: str) -> str | None:
    """The hashed id of the person a stored thread belongs to; None for a thread that was never keyed."""
    found = _KEY.match(thread)
    return found.group(1) if found else None
