"""The `brief:` section of keystone.yaml."""

from __future__ import annotations

from datetime import time
from typing import Literal, Self

from pydantic import Field, model_validator

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict
from keystone.core.words import phrase

OURS = {"waiting": phrase("Waiting for you"), "due": phrase("Due today"), "calendar": phrase("Today"),
        "happened": phrase("What happened"), "standing": phrase("From your standing agents")}
"""keystone's own sections, in the order they come in, and their titles."""


class OwnSection(Strict):
    """A section of the project's own: a question to one of its agents, or code."""

    title: str = Field(description="as the person reads it")
    ask: str | None = Field(default=None, description=(
        "a question that an agent answers for the person, checked like any answer. It costs a run for each brief"))
    agent: str | None = Field(default=None, description="with `ask`: which agent (default: the entry agent)")
    only_changed: bool = Field(default=False, description=(
        "with `ask`: left out while nothing its answer rests on is another than in the last brief that had it"))
    code: ImplSpec | None = Field(default=None, description=(
        "`{impl: pkg.mod:make}`: `make()` gives a function (person, look) -> a text, a list of lines, or None when "
        "there is nothing to say; `look` has `since`, `now`, `zone`, `names` and "
        "`preferences`, what the person set"))

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.ask is None) == (self.code is None):
            raise ValueError("a section has `ask` or `code`")
        if self.ask is None and (self.agent is not None or self.only_changed):
            raise ValueError("`agent` and `only_changed` go with `ask`")
        return self


class BriefConfig(Strict):

    at: time = Field(default=time(8), description="when it comes, for who names no time of their own")
    every: Literal["day", "workday"] = Field(default="day", description="the days, for who names none")
    sections: list[str] | None = Field(default=None, description=(
        f"what is in it, in this order: {', '.join(f'`{name}`' for name in OURS)} and those of `own` (default: all)"))
    own: dict[str, OwnSection] = Field(default_factory=dict, description="sections of the project's own, by name")
    titles: dict[str, str] = Field(default_factory=dict, description="other titles for keystone's own sections")
    lines: int = Field(default=8, ge=1, description="lines in one section; the rest is counted")
    seconds: float = Field(default=120.0, gt=0, le=240, description=(
        "how long one section may take; one that takes longer is named and left out"))

    @model_validator(mode="after")
    def _known(self) -> Self:
        if both := set(self.own) & set(OURS):
            raise ValueError(f"'{sorted(both)[0]}' is a section of keystone's own: give yours another name")
        there = {*OURS, *self.own}
        for name in (*(self.sections or []), *self.titles):
            if name not in there:
                raise ValueError(f"there is no section '{name}': {', '.join(sorted(there))}")
        return self

    def named(self, display: Display = DEFAULT_DISPLAY) -> dict[str, str]:
        """The sections in their order, with their titles."""
        titles = {name: display.say(title) for name, title in OURS.items()} | self.titles
        titles |= {name: own.title for name, own in self.own.items()}
        return {name: titles[name] for name in self.sections or [*OURS, *self.own]}
