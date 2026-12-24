"""What a brief is made of, and how it reads as a text."""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, Field

from keystone.core.dates import weekday_and_day
from keystone.core.display import Display
from keystone.core.words import phrase
from keystone.storage.notices import MORE

LONGEST_LINE = 200
TITLE, UNREAD = phrase("Your brief for {}"), phrase("Could not be read")
NOTHING = phrase("Nothing needs you today.")
MARKS = re.compile(r"^\s*(?:[-*>]|#+)\s+", re.M)


def in_line(text: str, most: int = LONGEST_LINE) -> str:
    """A text as one line: a title that somebody else wrote can't begin a section of its own."""
    said = " ".join(MARKS.sub("", text).split())
    return said if len(said) <= most else said[:most - 1].rstrip() + "…"


class Item(BaseModel):
    """One line of a section, with what it leads to."""

    text: str
    kind: str | None = None
    """What it is about, as `GET /notices` and `GET /waiting` name it."""
    id: str | None = None
    thread_id: str | None = None


class Part(BaseModel):
    name: str
    title: str
    items: list[Item] = Field(default_factory=list)
    more: int = 0
    """Lines that are left out."""
    text: str = ""
    """What the project's own code wrote, or how an agent's answer begins."""
    whole: str = ""
    """That answer as it was given, with its tables and what it says of itself."""
    failed: str | None = None
    """Why it could not be read."""

    @property
    def says(self) -> bool:
        return bool(self.items or self.text or self.failed)

    def written(self, display: Display) -> str:
        lines = [f"- {item.text}" for item in self.items]
        lines += [f"- {display.say(MORE, self.more)}"] if self.more else []
        return "\n".join([self.title, *lines, *([self.text] if self.text else [])])


class Brief(BaseModel):
    day: date
    at: datetime
    parts: list[Part] = Field(default_factory=list)

    def title(self, display: Display) -> str:
        return display.say(TITLE, weekday_and_day(self.day, display))

    def text(self, display: Display) -> str:
        """The whole of it: the sections, then those that could not be read, by name."""
        failed = [f"- {p.title}: {p.failed}" for p in self.parts if p.failed]
        said = [p.written(display) for p in self.parts if not p.failed]
        said += ["\n".join([display.say(UNREAD), *failed])] if failed else []
        return "\n\n".join(said) or display.say(NOTHING)
