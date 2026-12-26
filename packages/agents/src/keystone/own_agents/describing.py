"""A person says in their own words whom they need, and a model reads from it what has to be kept: a name, a label, the
job in a sentence, and when it works by itself. Their words stay as they are and are what the agent goes by. What the
job can't begin without is asked back."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from keystone.core.principal import Principal
from keystone.core.standing import Schedule, Weekday
from keystone.core.strict import Strict
from keystone.models.forms import reply

if TYPE_CHECKING:
    from keystone.own_agents.book import OwnAgents

TASK = """\
A person describes a teammate they want: an agent that stays, with a job of its own. Read from their words what is \
kept about it. Do not do the job, and add no wishes, figures or conditions of your own.

- They may ask for any kind of job. What it can use: {tools}.
- It works by itself only where their words say so: at set times, regularly, or "keep an eye on". Otherwise it works \
when asked, and `every` stays empty.
- Ask a question only when the job can't begin without the answer and they alone know it: which one of several things, \
or the line at which to tell them. Ask at most one, the most important, with two to four likely answers. How it \
writes, how long, how often and what it is called are yours to decide; they can change it any time. When in doubt, \
ask nothing.
- Write to them as "you", in the language they write in: "Writes your letters", never "the person".{names}"""


class Question(BaseModel):
    ask: str = Field(description="one short question")
    options: list[str] = Field(default_factory=list, description="two to four likely answers, a few words each")


class Teammate(BaseModel):
    name: str = Field(description=(
        "the name they gave it. If they gave none, a short first name that none of theirs has yet"))
    label: str = Field(description="its trade in one or two words, as: Research, Letters, Fare watch")
    does: str = Field(description="its job in one short sentence, as said to them: Writes your letters, warm and short")
    every: Literal["day", "workday", "week", "month", "minutes"] | None = Field(default=None, description=(
        "how often it works by itself. To keep an eye on something: minutes, with 60 unless they say another"))
    on: list[Weekday] = Field(default_factory=list, description="the days, for every week")
    day_of_month: int | Literal["last"] | None = Field(default=None, description="for every month")
    minutes: int | None = Field(default=None, description="for every so many minutes")
    at: list[str] = Field(default_factory=list, description="the times of day, as 08:00; empty when not said")
    goal: str = Field(default="", description="with `every`: what it does each time, whole in itself")
    tell: Literal["always", "changes"] = Field(default="changes", description=(
        "with `every`: always, for something they want each time, as a list each Monday; changes: only what is new or "
        "crosses the line they named"))
    question: Question | None = Field(default=None, description="only what the job can't begin without")


class Changed(Teammate):
    instructions: str = Field(description=(
        "the whole description as it holds from now on: their words before, changed only where they now want it, and "
        "in their voice (I, me, our). In the other fields too, repeat what stays as it is"))


class Described(Strict):
    """What a person said, and what was there before it."""

    text: str
    before: dict[str, Any] | None = None
    """What is kept now, as the last answer gave it, to answer its question or to change it."""
    question: str | None = None
    """The question that `text` answers."""


async def described(book: OwnAgents, person: Principal, said: Described, timezone: str) -> dict[str, Any]:
    """`{agent, job, question}`. Nothing is kept yet. A new one may use all there is; its person can take some away."""
    await book.keystone.prepare()  # its tools may stand on a server that was not there yet
    tools = book.choices()
    names = ", ".join(a.name for a in await book.all(person))
    task = TASK.format(tools="; ".join(tools.values()), names=f"\n- Theirs are called: {names}." if names else "")
    before, words = said.before or {}, said.text.strip()
    if said.question:
        words = f"{before.get('instructions', '')}\n{said.question} {words}".strip()
        before = {}
    asked = words if not before else (
        f"It is there already:\n{json.dumps(before, ensure_ascii=False)}\n\nWhat they want changed:\n{words}")
    form = Changed if before else Teammate
    got = await reply(book.keystone.models, book.keystone.agents[book.entry].model, task, asked, form,
                      person=person.user_id, effort="low")
    agent: dict[str, Any] = {"name": got.name, "label": got.label, "does": got.does}
    agent |= {"instructions": got.instructions} if isinstance(got, Changed) else {
        "instructions": words, "tools": list(tools)}
    return {"agent": agent, "job": _job(got, timezone),
            "question": got.question.model_dump() if got.question and not said.question else None}


def _job(got: Teammate, timezone: str) -> dict[str, Any] | None:
    if got.every is None:
        return None
    given: dict[str, Any] = {"every": got.every, "timezone": timezone, **({"at": got.at} if got.at else {})}
    needs: dict[str, dict[str, Any]] = {"week": {"on": got.on or ["monday"]}, "month": {"day": got.day_of_month or 1},
                                        "minutes": {"minutes": got.minutes or 60}}
    given |= needs.get(got.every, {})
    try:
        schedule = Schedule.model_validate(given)
    except ValidationError:  # a time that is none: at the usual one
        schedule = Schedule.model_validate({k: v for k, v in given.items() if k != "at"})
    return {"goal": got.goal or got.does, "tell": got.tell,
            "trigger": {"kind": "schedule", "schedule": schedule.model_dump(mode="json")}}
