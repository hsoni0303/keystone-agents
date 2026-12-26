"""The `preferences:` section of keystone.yaml."""

from __future__ import annotations

import re
from typing import Any, Literal, Self

from pydantic import Field, TypeAdapter, ValidationError, field_validator, model_validator

from keystone.core.quiet import NONE, checked_days, checked_hours
from keystone.core.strict import Strict
from keystone.core.weekdays import Weekday

LONGEST = 1_000
"""Characters of a text field that says nothing else."""
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
Applied = Literal["language", "timezone", "currency"]
OURS = ("language", "timezone", "currency", "notify", "quiet_hours", "quiet_days", "captchas", "trusted_sites",
        "closed_sites")


class OwnField(Strict):
    """A field of the app's own: one line a person sets, checked by its type."""

    type: Literal["text", "number", "yes_no", "choice", "choices"] = Field(default="text", description=(
        "what it holds: `choice` one of `options`, `choices` several"))
    options: list[str] = Field(default_factory=list, description="what may be chosen")
    default: Any = Field(default=None, description="what counts until the person sets it")
    about: str = Field(default="", description="what it is for, as your app shows it")
    told: bool = Field(default=False, description="whether agents are told of it with each question")
    most: int = Field(default=LONGEST, ge=1, description="characters a text may have")

    @model_validator(mode="after")
    def _whole(self) -> Self:
        if self.type.startswith("choice") != bool(self.options):
            raise ValueError("`options` go with `choice` and `choices`, and those need some")
        if self.default is not None:
            self.checked(self.default)
        return self

    def checked(self, value: Any) -> Any:
        """The value as it is kept; a `ValueError` that says what is wrong with it."""
        kinds: dict[str, Any] = {"number": int | float, "yes_no": bool, "choices": list[str]}
        try:
            found = TypeAdapter(kinds.get(self.type, str)).validate_python(value, strict=True)
        except ValidationError as exc:
            raise ValueError(exc.errors()[0]["msg"]) from None
        if self.options and (wrong := set([found] if isinstance(found, str) else found) - set(self.options)):
            raise ValueError(f"'{sorted(wrong)[0]}' is none of: {', '.join(self.options)}")
        if isinstance(found, str) and len(found) > self.most:
            raise ValueError(f"it may have {self.most:,} characters")
        return found


class PreferencesConfig(Strict):

    apply: list[Applied] = Field(default_factory=list, description=(
        "what a person's settings change in their answers: `language` (what they are answered in), `timezone` (the "
        "times they are shown and their agents work by), `currency` (agents are told which one they think in; no "
        "amount is converted by itself). None: they are only kept for your app"))
    languages: list[str] = Field(default_factory=list, description=(
        "the languages offered, as `en` or `pt-BR`; empty: any"))
    quiet_hours: str = Field(default=NONE, description=(
        "when nothing is sent to those who set no hours of their own, as `22:00-07:00` on each one's own clock. What "
        "happens then is in the list of `notices:` at once, and is sent together when the hours end"))
    quiet_days: list[Weekday] = Field(default_factory=list, description=(
        "days on which nothing is sent to those who set none of their own, as `[saturday, sunday]`"))
    fields: dict[str, OwnField] = Field(default_factory=dict, description="fields of your app's own, by name")

    @field_validator("quiet_hours")
    @classmethod
    def _hours(cls, hours: str) -> str:
        return checked_hours(hours)

    @field_validator("quiet_days")
    @classmethod
    def _days(cls, days: list[Weekday]) -> list[str]:
        return checked_days(list(days))

    @field_validator("fields")
    @classmethod
    def _named(cls, fields: dict[str, OwnField]) -> dict[str, OwnField]:
        for name in fields:
            if not NAME.fullmatch(name):
                raise ValueError(f"'{name}' is no name for a field: small letters, digits and _")
            if name in OURS:
                raise ValueError(f"'{name}' is there already")
        return fields
