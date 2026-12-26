"""Following something all the time: `updates` tells a person of whatever is new on what they named. What there is to
tell comes from a feed of the project's own; keystone remembers what was told, so that each thing is told once, and
once more when it has become a bigger one."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, Field, field_validator

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.plugins import called
from keystone.core.principal import Principal
from keystone.core.standing import Cause, StandingError
from keystone.core.words import phrase
from keystone.standing.triggers import Look, Seen, Trigger

if TYPE_CHECKING:
    from keystone.standing.book import Standing

FORGET = timedelta(days=14)
"""How long a key is remembered after the feed last had it."""
A_DAY, SOONEST = timedelta(days=1), timedelta(minutes=1)
SHOWN = 8
MOST_HELD = 100
AT_ANY = phrase("at any update on {}")
IS_NEW, ARE_NEW = phrase("There is something new on {}."), phrase("There are {n} updates on {about}.")
HOW = ("What is new is held for you as {ref}. Say that first, in a sentence or two, then at most three short lines "
       "on what goes with it. Don't tell again what the person knew before.")
MORE = " {n} more came that are not in it: say so."


class Update(BaseModel):
    """One thing that a feed has to tell."""

    about: str
    """Which of the names it is about."""
    key: str
    """What it is known by, as `harbour 2026-06-01 closed`: the same thing has the same key at every look, whoever
    reports it."""
    level: int = 1
    """How big it is. It is told again only at a higher level than it was told at."""
    text: str
    """What happened, in a sentence."""
    pressing: bool = False
    """It is told at once, however much was told today."""


class Updates(BaseModel):
    items: list[Update] = Field(default_factory=list)
    """Everything of the last days, told or not: which of it is new is not for the feed to know."""
    again: timedelta = timedelta(minutes=15)
    """When to look again."""
    outside: bool = True
    """The texts are what people outside wrote (headlines, posts): agents read them fenced. False: your own words."""


class Feed(Protocol):
    """What a project fills. No model is called for it."""

    async def read(self, person: Principal, names: list[str]) -> Updates:
        """What there is on these names, as the person may see it. A `StandingError` for a name it doesn't know: then
        the agent is not set up, and whoever asked reads why."""
        ...


class UpdatesTrigger(Trigger):
    """Something is new on one of `names`. The feed says when to look; how often its agent runs is held down by
    `standing.most_a_day`, and what comes after that is told together later."""

    kind = "updates"
    names: list[str] = Field(min_length=1, max_length=50)
    feed: str | None = None
    """Which one, where the project has several."""

    @field_validator("names")
    @classmethod
    def _each_once(cls, names: list[str]) -> list[str]:
        found = {name.casefold(): name for name in reversed([" ".join(n.split()) for n in names]) if name}
        if not found:
            raise ValueError("name what is followed")
        return list(reversed(found.values()))

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return display.say(AT_ANY, ", ".join(self.names))

    def _feed(self, standing: Standing) -> Feed:
        if self.feed is None and len(standing.feeds) != 1:
            raise StandingError("say which feed", fix=f"there are: {', '.join(standing.feeds)}")
        name = self.feed or next(iter(standing.feeds))
        if name not in standing.feeds:
            raise StandingError(f"there is no feed '{name}'", fix=f"there are: {', '.join(standing.feeds)}")
        return standing.feeds[name]

    async def check(self, look: Look) -> Seen:
        standing: Standing = look.services["standing"]
        if look.person is None:
            raise StandingError("nobody is there to read as")
        person = await look.person()
        found = await called(self._feed(standing).read, person, list(self.names))
        if not isinstance(found, Updates):
            raise KeystoneError("the feed gave no Updates", fix="return keystone.standing.Updates")
        now, before = look.now, look.seen
        told: dict[str, list[Any]] = {k: v for k, v in (before.get("told") or {}).items()
                                      if datetime.fromisoformat(v[1]) > now - FORGET}
        new: dict[str, Update] = {}
        for item in found.items:
            if item.key not in told or item.level > told[item.key][0]:
                new[item.key] = max(new.get(item.key, item), item, key=lambda i: i.level)
            told[item.key] = [max(item.level, told.get(item.key, [item.level])[0]), now.isoformat()]
        seen = Seen(next_at=now + max(found.again, SOONEST))
        if look.first:
            return seen.model_copy(update={"seen": {"told": told}})
        ran = [at for at in before.get("ran") or [] if datetime.fromisoformat(at) > now - A_DAY]
        held = list(before.get("held") or [])
        room = len(ran) < standing.config.most_a_day
        ready = [i for i in new.values() if room or i.pressing]
        waits = [i.model_dump(include={"about", "text"}) for i in new.values() if not (room or i.pressing)]
        out = (held if room else []) + [i.model_dump(include={"about", "text"}) for i in ready]
        held = ([] if room else held + waits)[-MOST_HELD:]
        kept = {"told": told, "ran": [*ran, *([now.isoformat()] if out else [])], "held": held}
        return seen.model_copy(update={"seen": kept, "fired": self._cause(out, found.outside, look.display)
                                       if out else None})

    def _cause(self, out: Sequence[dict[str, str]], outside: bool, display: Display) -> Cause:
        about = ", ".join(dict.fromkeys(i["about"] for i in out))
        return Cause(kind=self.kind, words=display.say(IS_NEW, about) if len(out) == 1 else
                     display.say(ARE_NEW, n=len(out), about=about), facts={"about": about, "new": len(out)},
                     hint=HOW + (MORE.format(n=len(out) - SHOWN) if len(out) > SHOWN else ""),
                     brought=list(out[:SHOWN]), outside=outside)
