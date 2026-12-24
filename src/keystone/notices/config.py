"""The `notices:` section of keystone.yaml."""

from __future__ import annotations

from datetime import time
from typing import Literal, get_args

from pydantic import Field, field_validator

from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict
from keystone.storage.notices import Kind


class RemindConfig(Strict):
    """Reminders to who can decide on a request, while nobody has."""

    after_days: int = Field(default=2, ge=1, description=(
        "days after it was sent until the first one; a kind may have its own (`remind_after_days` in requests.yaml)"))
    every_days: int = Field(default=2, ge=1, description="days between one and the next about the same request")
    most: int = Field(default=3, ge=1, description="how many a person gets about one request")
    at: time = Field(default=time(9), description="when they come, on the person's own clock: one message for all")
    every: Literal["day", "workday"] = Field(default="workday", description="the days they come on")


class NoticesConfig(Strict):

    deliver: ImplSpec | None = Field(default=None, description=(
        "`{impl: pkg.mod:make}`: `make()` gives what is called with each notice and its person: send push or mail "
        "from there. The notice is listed either way, and a person who set `notify` gets what they set"))
    keep_days: int = Field(default=90, ge=1, description="how long a notice is kept")
    remind: RemindConfig | None = Field(default=None, description=(
        "remind who can decide on a request that waits; `{}` switches it on (default: nobody is reminded)"))
    breaks_through: list[str] = Field(default_factory=lambda: ["brief"], description=(
        "what is sent at once in a person's quiet hours too, by `kind` or `kind.what`, as `[brief, standing.trouble]` "
        "(default: the brief, whose time they chose themselves). What else happens then is sent together when they end "
        "(`preferences.quiet_hours`)"))

    @field_validator("breaks_through")
    @classmethod
    def _kinds(cls, given: list[str]) -> list[str]:
        for name in given:
            if (kind := name.partition(".")[0]) not in get_args(Kind):
                raise ValueError(f"there is no kind of notice '{kind}': {', '.join(get_args(Kind))}")
        return given
