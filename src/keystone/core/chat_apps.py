"""An account of a chat app (Telegram, …) that belongs to a person here."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from keystone.core.errors import KeystoneError
from keystone.core.results import utcnow


class ChatAppError(KeystoneError):
    code = "chat_app.refused"


class Link(BaseModel):
    """Who writes from an account. It is made with a code the person got where they are signed in."""

    model_config = ConfigDict(frozen=True)

    app: str
    account: str
    """The account's id in the app."""
    owner: str
    person: dict[str, Any]
    """The person as they are written down (`kept_person`): without their token."""
    name: str = ""
    """What the app calls the account."""
    thread: str | None = None
    """The chat they are in, by its id for the person."""
    linked_at: datetime = Field(default_factory=utcnow)
