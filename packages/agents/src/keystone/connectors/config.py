"""The `connectors:` section of keystone.yaml: which accounts people may connect.

```yaml
connectors:
  keys: [env:CONNECTORS_KEY]          # seals what opens people's accounts; put a new key first to change it
  redirect_url: https://desk.example.org/connected    # where a sign-in comes back to: a page of your app
  providers:
    office:    {kind: imap, imap: mail.example.org, smtp: mail.example.org}
    google:    {kind: google, client_id: env:GOOGLE_ID, client_secret: env:GOOGLE_SECRET}
    microsoft: {kind: microsoft, client_id: env:MS_ID, client_secret: env:MS_SECRET, tenant: common}
    diary:     {kind: caldav, url: https://dav.example.org/}
    ours:      {impl: desk.mail:OurMail, config: {url: https://mail.internal}}
```
"""

from __future__ import annotations

from datetime import time
from typing import Any, Self

from pydantic import Field, SecretStr, model_validator

from keystone.connectors.sending import SendLimits
from keystone.core.strict import Strict


class ReadLimits(Strict):
    """What the agents' tools read at once."""

    mails: int = Field(default=10, ge=1, le=50, description="mails a search shows")
    events: int = Field(default=50, ge=1, le=500, description="events a look at the calendar shows")
    days: int = Field(default=31, ge=1, le=366, description="days one look at the calendar spans")
    body_chars: int = Field(default=20_000, ge=500, description="characters of a mail that are read")


class WorkingHours(Strict):
    """When `free_times` looks for a time to meet."""

    start: time = Field(default=time(9), description="the first time offered begins no earlier")
    end: time = Field(default=time(17), description="and ends no later")
    weekends: bool = Field(default=False, description="look on the days of the weekend too")
    step_minutes: int = Field(default=30, ge=5, le=120, description="times begin on this grid")
    lead_minutes: int = Field(default=60, ge=0, description="no time sooner than this from now")

    @model_validator(mode="after")
    def _a_day(self) -> Self:
        if self.end <= self.start:
            raise ValueError("working hours end after they start")
        return self


class ConnectorsConfig(Strict):
    keys: list[SecretStr] = Field(default_factory=list, description=(
        "secrets of 32 characters or more (env:NAME) that seal what opens people's accounts: the first seals, the "
        "others still open. Needed with `storage:`; without one, connections last as long as the process"))
    providers: dict[str, dict[str, Any]] = Field(default_factory=dict, description=(
        "the accounts people may connect, by a name of yours: `{kind: imap | google | microsoft | caldav, …}` or "
        "`{impl: pkg.mod:Class, config: {…}}`"))
    redirect_url: str | None = Field(default=None, description=(
        "the page of your app a sign-in comes back to, as registered with the provider"))
    most: int = Field(default=10, ge=1, description="accounts a person may connect")
    send_from: list[str] = Field(default_factory=lambda: ["web", "chat"], description=(
        "the `channel` of a signed-in person that may connect and send; others may only look"))
    sending: SendLimits = Field(default_factory=SendLimits, description="what sending is held to")
    reading: ReadLimits = Field(default_factory=ReadLimits, description="what the agents' tools read at once")
    sort_model: str | None = Field(default=None, description=(
        "the model that tells which new mail matters, where a standing agent was told what does (default: the "
        "project's first)"))
    hours: WorkingHours = Field(default_factory=WorkingHours, description="when to look for a time to meet")
