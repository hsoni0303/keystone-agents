"""One task's time in sandboxes: its inputs staged as files, its code run step by step, and what came back read as
untrusted data. Data the code asks for with `fetch` never needs a network: the code waits while the host gets the rows
as the person who asks and puts them in place.

A sandbox that fails is not the end of what was made in it. The task goes on in another, where the steps that had ended
are run again, in order and with the data they had fetched. The step that was running is not: it may be the cause, so
the model is told and decides. Each name a step leaves has a mark of its value; one that comes out different the second
time (the clock, chance) is told to the model too, and said with the answer."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, Field

from keystone.core.errors import KeystoneError
from keystone.core.units import TIME_KINDS
from keystone.sandbox.config import DataTaskConfig
from keystone.sandbox.docker import HARNESS
from keystone.sandbox.harness import Harness, Said, SandboxGoneError, Wanted

MOST_FETCHES = 20
MOST_MOVES = 3
"""Sandboxes that may fail under one task without its code being to blame."""
LOOK_CHARS = 40_000
NAMES_SHOWN = 10
AGAIN_CHARS, PRINTED_CHARS = 1_500, 300


class Input(BaseModel):
    """One list (or the figures) the code may read, and the held result it came from."""

    rows: list[dict[str, Any]]
    ref: str
    source: str = Field(default="an earlier step", description="where it came from, in words a person can read")
    units: dict[str, str] = Field(default_factory=dict)
    meanings: dict[str, str] = Field(default_factory=dict)
    complete: bool = True
    outside: bool = False
    doubted: bool = Field(default=False, description="the result it comes from is itself not verified")

    def staged(self) -> bytes:
        dates = [c for c, unit in self.units.items() if unit in TIME_KINDS]
        return json.dumps({"rows": self.rows, "dates": dates}, default=str).encode()


Fetch = Callable[[str, dict[str, Any]], Awaitable[Input]]
"""Gets the rows of a data tool as the person who asks; raises `KeystoneError` when it may not or can't."""
Another = Callable[[SandboxGoneError], Awaitable[Harness]]
"""Gives a sandbox in place of the one that is gone."""


class StepResult(Said):
    """What came of a step, and what the host has to say about it."""

    note: str = Field(default="", description="what the model must know of a move to another sandbox")
    gone: bool = Field(default=False, description="the step was running when its sandbox failed: it made nothing")
    lost: bool = Field(default=False, description="what was made before this step is gone, and could not be made again")


class _Done(BaseModel):
    """A step that ended."""

    code: str
    said: Said


GONE = {
    "stopped": "the sandbox stopped working while this step ran, and another one took over",
    "memory": "the step used more memory than the sandbox has, which ended it; another sandbox took over",
    "ended": "the step ended the program; another sandbox took over",
    "late": "the step took longer than {seconds} seconds and did not stop when asked, so it was ended; another sandbox "
            "took over"}
NOTHING_MADE = "The inputs are there."
NOTHING_LOST = "What the earlier steps made was made again and is there: go on from it."
LOST = ("Every name and file the code made is gone; the inputs are there again. Do again what you still need, then "
        "go on.")
NOT_AGAIN = {"stopped": "This step was not run again.",
             "memory": "This step was not run again: do it with less memory, for instance in parts.",
             "ended": "This step was not run again.", "late": "This step was not run again."}


class Session:
    """One process in the sandbox runs every step (`Harness`), so names last as long as the task does."""

    def __init__(self, harness: Harness, inputs: dict[str, Input], config: DataTaskConfig, another: Another, *,
                 seconds: float, fetch: Fetch | None = None, show_rows: int = 25,
                 tell: Callable[..., object] = lambda event, **data: None) -> None:
        self.harness = harness
        self.inputs = dict(inputs)
        self.config = config
        self.another = another
        self.fetch = fetch
        self.show_rows = show_rows
        self.tell = tell
        self.opened: set[str] = set()
        self.changed: dict[str, None] = {}
        """Names that came out different when their step was run again."""
        self._given = list(inputs)
        self._ends = time.monotonic() + seconds
        self._fetched: list[tuple[str, dict[str, Any], str]] = []
        self._refused: dict[str, str] = {}
        self._done: list[_Done] = []
        self._moves = 0
        self._fresh = False
        self._note = ""
        self._lost = False

    async def start(self) -> None:
        """Put in place what the code may read."""
        await self.harness.send([*((_place(name), given.staged()) for name, given in self.inputs.items()),
                                 *((_why_not(name), why.encode()) for name, why in self._refused.items())])

    def forget(self) -> None:
        """Start over: the next step finds none of the names made so far, and nothing opened."""
        self._fresh = True
        self._done.clear()
        self.opened.clear()

    async def look(self, code: str) -> StepResult:
        """Run a step of ours that shows the inputs. It leaves no trace: what the model's code reads counts from its
        own first step."""
        done = await self.run(code, LOOK_CHARS, ours=True)
        self.forget()
        return done

    async def run(self, code: str, max_chars: int | None = None, *, ours: bool = False) -> StepResult:
        """Run one step. One that had not begun when the sandbox failed runs in the next; so does one of `ours`."""
        while True:
            try:
                said = await self._step(code, max_chars or self.config.max_output_chars)
            except SandboxGoneError as gone:
                state = await self._move(gone)
                if gone.cause != "stopped" or (gone.began and not ours):
                    why = f"{GONE[gone.cause].format(seconds=self.config.step_s)}. {state} {NOT_AGAIN[gone.cause]}"
                    return self._result(logs=gone.printed, error=why, late=gone.cause == "late", gone=True)
                self._remark("before this step", state)
            else:
                self._done.append(_Done(code=code, said=said))
                return self._result(**said.model_dump())

    def _result(self, **fields: Any) -> StepResult:
        made = StepResult(**{**fields, "note": self._note, "lost": self._lost})
        self._note, self._lost = "", False
        return made

    def _remark(self, when: str, state: str) -> None:
        """What the model is told with its next step, when a move it did not see has changed something."""
        if state not in (NOTHING_LOST, NOTHING_MADE):
            self._note = f"(The sandbox failed {when}, and another one took over. {state})"

    async def again(self, steps: list[str]) -> dict[str, Any] | None:
        """The answer these steps come to when they run once more from the start, apart from all the code made so far;
        None when they come to none."""
        try:
            return (await self.harness.ask({"do": "again", "steps": steps, "inputs": self._given,
                                            "show_rows": self.show_rows}, self.config.step_s)).answer
        except SandboxGoneError as gone:
            self._remark("while the answer was checked", await self._move(gone))
            return None

    async def _step(self, code: str, max_chars: int) -> Said:
        fresh, self._fresh = self._fresh, False
        said = await self.harness.ask({"do": "step", "code": code, "inputs": self._given, "fresh": fresh,
                                       "max_chars": max_chars, "show_rows": self.show_rows,
                                       "fetches": len(self._fetched)},
                                      self.config.step_s, self._answer)
        self.opened |= {name for name in said.opened if name in self.inputs}
        return said

    async def _answer(self, wanted: Wanted, fetched: int) -> tuple[str, bytes]:
        """The file the waiting code gets for its `fetch`: the rows, or why there are none."""
        self._fetched.append((wanted.tool, wanted.arguments, wanted.name))
        why = f"{wanted.tool}: "
        if self.fetch is None:
            why += "there are no data tools here; work with the inputs"
        elif fetched > MOST_FETCHES:
            why += f"one step may fetch {MOST_FETCHES} times: fetch more rows at once, or use more steps"
        else:
            try:
                got = await self.fetch(wanted.tool, wanted.arguments)
            except KeystoneError as exc:
                why += exc.advice
            else:
                self.inputs[wanted.name] = got
                return _place(wanted.name), got.staged()
        self._refused[wanted.name] = why
        return _why_not(wanted.name), why.encode()

    async def _move(self, gone: SandboxGoneError) -> str:
        """Go on in another sandbox, with what the ended steps had made; returns how things stand there."""
        began, steps, cause = time.monotonic(), len(self._done), gone.cause
        while True:
            self._moves += gone.cause == "stopped"
            if self._moves > MOST_MOVES:
                raise gone
            self.harness = await self.another(gone)
            self._fresh = False
            try:
                await self.start()
                state = await self._make_again()
                break
            except SandboxGoneError as failed:
                gone = failed
                if failed.cause != "stopped":  # the steps themselves do it, when they run in one go
                    self._lose()
        self.tell("sandbox.moved", why=cause, repeated=len(self._done), lost=steps - len(self._done),
                  changed=len(self.changed), seconds=round(time.monotonic() - began, 2))
        return state

    def _lose(self) -> str:
        self._lost = self._fresh = True
        self._done.clear()
        return LOST

    async def _make_again(self) -> str:
        """Run the steps that had ended once more. It may take half of the time left: the rest is for going on."""
        if self._lost:
            return LOST
        if not self._done:
            return NOTHING_MADE
        late = [n for n, done in enumerate(self._done, 1) if done.said.late]
        steps = [done for done in self._done if not done.said.late]
        room = (self._ends - time.monotonic()) / 2
        if not steps or sum(done.said.took for done in steps) > room:
            return self._lose()
        said = await self.harness.ask({
            "do": "repeat", "steps": [done.code for done in steps], "inputs": self._given, "fetched": self._fetched,
            "max_chars": self.config.max_output_chars, "show_rows": self.show_rows}, room)
        if len(said.repeated) < len(steps) or said.repeated[-1].late:
            return self._lose()
        parts = [NOTHING_LOST]
        if late:
            parts.append(f"But for step {', '.join(map(str, late))}, which had run out of time and was left out: what "
                         "it had made is gone.")
        differs = [told for done, now in zip(steps, said.repeated, strict=True) if (told := self._compared(done, now))]
        if differs:
            parts.append("Not all of it is as it was, for these steps do not give the same twice. Use what is there "
                         "now, not what you saw before:\n" + "\n".join(differs)[:AGAIN_CHARS] + "\n")
        self._done = [_Done(code=done.code, said=now) for done, now in zip(steps, said.repeated, strict=True)]
        return " ".join(parts)

    def _compared(self, done: _Done, now: Said) -> str:
        """What a step gave this time that it had not given the first time; empty when all is the same."""
        before, first = done.said.marks, done.code.strip().partition("\n")[0]
        names = [n for n in {**before, **now.marks} if before.get(n) != now.marks.get(n) and n.isidentifier()]
        order = [n for n in names if n in before and n in now.marks and before[n][1] == now.marks[n][1]]
        values = [n for n in names if n not in order]
        self.changed |= dict.fromkeys(values)
        said = [f"{', '.join(some[:NAMES_SHOWN])} {how}" for some, how in (
            (values, "came out different"), (order, "with its rows in another order")) if some]
        printed = _printed(now)
        if printed != _printed(done.said):
            said.append(f"it printed something else: {printed[:PRINTED_CHARS]}")
        return f"- `{first[:80]}`: {'; '.join(said)}" if said else ""


def _printed(said: Said) -> str:
    return "\n".join(text for text in (said.logs.strip(), said.output or "", said.error or "") if text)


def _place(name: str) -> str:
    return f"{HARNESS}/inputs/{name}.json"


def _why_not(name: str) -> str:
    return f"{HARNESS}/inputs/{name}.refused"
