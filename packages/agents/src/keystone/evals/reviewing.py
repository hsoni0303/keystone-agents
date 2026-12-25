"""Answers that people or judges found wrong, made into cases: the question is there, and what is right is for a person
to say. So a fault that was found once is looked for from then on."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from keystone.core import yamlio
from keystone.core.errors import ConfigError, Location

SHOWN = 600
PAGE = 50


class Said(BaseModel):
    good: bool
    comment: str = ""


class Fault(BaseModel):
    """One of them, as `GET /review/{code}` tells it."""

    code: str
    agent: str
    question: str = ""
    earlier: list[str] = Field(default_factory=list)
    """What was asked before it in the chat."""
    text: str = ""
    wrong: list[str] = Field(default_factory=list)
    scores: list[Said] = Field(default_factory=list)
    steps: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def id(self) -> str:
        return f"review-{self.code}"

    def about(self) -> str:
        """What whoever completes the case needs to know."""
        tools = dict.fromkeys(s["name"] for s in self.steps if s.get("kind") == "tool")
        lines = [f"Found wrong: {', '.join(self.wrong)}.", *(f"Said of it: {s.comment}" for s in self.scores
                                                             if s.comment and not s.good)]
        lines += [f"Tools used: {', '.join(tools)}."] if tools else []
        return "\n".join([*lines, f"It answered: {' '.join(self.text.split())[:SHOWN]}"])

    def draft(self) -> dict[str, Any]:
        """The case but for `expect` (and `truth`). A file with one that is left empty can't be run, and says where."""
        asked = [*self.earlier, self.question]
        return {"id": self.id, "about": self.about(), "agent": self.agent, "tags": ["review"],
                "ask": asked if len(asked) > 1 else self.question, "expect": {}}


def to_draft(faults: Iterable[Fault], known: Iterable[str] = ()) -> list[Fault]:
    """Those to make a case of: not known yet, with their words (an incognito chat's are not kept), and each question
    once."""
    seen, asked, found = set(known), set(), []
    for fault in faults:
        question = (fault.agent, *(" ".join(q.casefold().split()) for q in (*fault.earlier, fault.question)))
        if fault.question and fault.id not in seen and question not in asked:
            asked.add(question)
            found.append(fault)
    return found


def counted(faults: Iterable[Fault]) -> str:
    """What goes wrong how often, for each agent, the most frequent first."""
    many = Counter((f.agent, why) for f in faults for why in f.wrong)
    return "\n".join(f"{n:4}  {agent}: {why}" for (agent, why), n in many.most_common())


def ids_in(file: Path) -> list[str]:
    """The cases a file has, also when some are not complete yet."""
    data = yamlio.read(file) if file.is_file() else None
    cases = data.get("cases") if isinstance(data, Mapping) else None
    return [str(c.get("id")) for c in cases or [] if isinstance(c, Mapping)]


def with_drafts(file: Path, faults: Iterable[Fault]) -> str:
    """The file's text with these cases at its end. What stands there stays as it is, comments and all."""
    new = [f.draft() for f in faults]
    before = file.read_text(encoding="utf-8") if file.is_file() else "name: review\ncases:\n"
    first = next((line for line in before.partition("cases:")[2].splitlines() if line.lstrip().startswith("- ")), "")
    indent = first[:len(first) - len(first.lstrip())]
    block = yaml.safe_dump(new, allow_unicode=True, sort_keys=False, width=110)
    text = before.rstrip("\n") + "\n" + "".join(f"{indent}{line}\n" if line else "\n" for line in block.splitlines())
    try:
        complete = len((yaml.safe_load(text) or {})["cases"]) == len(ids_in(file)) + len(new)
    except (yaml.YAMLError, KeyError, TypeError):
        complete = False
    if not complete:
        raise ConfigError("the cases can't be written at the end of this file", location=Location(file=str(file)),
                          fix="put `cases:` last in it, or name a new file with --to")
    return text
