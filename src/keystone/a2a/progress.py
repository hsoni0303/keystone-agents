"""A run as its A2A task: what the caller is told of the run's AG-UI events. They hear how far the work is, what the
person is asked, and the checked answer with its figures and files; never a draft, a tool call or what a model
thought."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from a2a.helpers.proto_helpers import new_data_part, new_message, new_text_part
from a2a.types.a2a_pb2 import (
    Artifact,
    Message,
    Part,
    Task,
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
)
from ag_ui.core import BaseEvent, CustomEvent, EventType, RunErrorEvent

from keystone.a2a.config import JSON, MARKDOWN
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.words import phrase

Told = TaskStatusUpdateEvent | TaskArtifactUpdateEvent
WORKING = TaskState.TASK_STATE_WORKING
WAITING = TaskState.TASK_STATE_INPUT_REQUIRED
OVER = frozenset({TaskState.TASK_STATE_COMPLETED, TaskState.TASK_STATE_FAILED, TaskState.TASK_STATE_CANCELED,
                  TaskState.TASK_STATE_REJECTED})
ENDED = {"finished": TaskState.TASK_STATE_COMPLETED, "failed": TaskState.TASK_STATE_FAILED,
         "cancelled": TaskState.TASK_STATE_CANCELED, "waiting": WAITING}
"""How a run ended, as the state of its task."""
ANSWER = "answer"
APPROVAL = "approval"
QUESTION = "question"
PROGRESS = "progress"
APPROVE_THERE = phrase("An action waits for the person's approval. They give it in their own app, where they are "
                       "signed in: it can't be given here.")
STOPPED = phrase("The task was stopped.")
AT_WORK, MAKING = phrase("{} is at work"), phrase("Making a file: {}")
PLAN_OF_ONE, PLAN = phrase("Working to a plan of 1 step"), phrase("Working to a plan of {} steps")


class TaskView:
    """The task as it stands after the events read so far. `label` names an agent for people; `files` gives the parts
    of an artifact the agent made; `display` holds the project's own words."""

    def __init__(self, task_id: str, context_id: str, *, label: Callable[[str], str] = str,
                 files: Callable[[dict[str, Any]], list[Part]] = lambda _: [],
                 display: Display = DEFAULT_DISPLAY) -> None:
        self.task_id = task_id
        self.context_id = context_id
        self.label = label
        self.files = files
        self.display = display
        self.state = TaskState.TASK_STATE_SUBMITTED
        self.message: Message | None = None
        self.artifacts: list[Artifact] = []
        self.asks: dict[str, Any] | None = None
        """What the person is asked, by an agent that waits for them or by one in its team that works on meanwhile."""
        self.seen = 0
        """How many of the run's events were read."""
        self.passing = False
        """The last thing told is only how far the work is: one may be left out."""
        self.at: int | None = None
        """When it came to stand so, in nanoseconds; None: now."""

    def read(self, event: BaseEvent) -> list[Told]:
        """Take one event in; what the caller is told of it."""
        self.seen += 1
        if event.type == EventType.RUN_STARTED:
            return [self.now(WORKING)]
        if isinstance(event, RunErrorEvent):
            if event.code == "run.cancelled":
                return [self.now(ENDED["cancelled"], self.display.say(STOPPED))]
            return [self.now(ENDED["failed"], event.message)]
        if event.type == EventType.RUN_FINISHED:
            return [self.waits()] if self.state == WAITING else [self.now(ENDED["finished"])]
        if isinstance(event, CustomEvent):
            return self._custom(event.name.removeprefix("keystone."), event.value)
        return []

    def _custom(self, name: str, value: Any) -> list[Told]:
        if name == "on_interrupt":
            if self.state != WAITING:  # several may wait: they are asked one after the other
                self.state, self.asks = WAITING, asked(value)
            return []
        data = value.get("data") or {} if isinstance(value, dict) else {}
        if name == "answer":
            return [self._made(artifact) for artifact in self.answer(data)]
        if name == "question.asked" and value.get("call_id"):  # the top agent's own question stops the run
            self.asks = asked(data)
            return [self.now(WORKING, self.asks["question"], self.asks)]
        if name == "steer.received":
            self.asks = None
        line = self._line(name, data)
        return [self.now(WORKING, line, {"kind": PROGRESS})] if line else []

    def _line(self, name: str, data: dict[str, Any]) -> str:
        if name == "delegation.started":
            return self.display.say(AT_WORK, self.label(str(data.get("member"))))
        if name == "plan.updated":
            steps = len((data.get("plan") or {}).get("steps") or [])
            return self.display.say(PLAN_OF_ONE) if steps == 1 else self.display.say(PLAN, steps)
        return self.display.say(MAKING, data.get("kind")) if name == "artifact.started" else ""

    def answer(self, said: dict[str, Any]) -> list[Artifact]:
        """The checked answer (`keystone.answer`) and the files that go out with it, as artifacts."""
        parts = [new_text_part(str(said.get("text") or ""), MARKDOWN), _figures(said)]
        made = [Artifact(artifact_id=f"{self.task_id}-{ANSWER}", name=ANSWER, parts=parts)]
        for one in (said.get("data") or {}).get("artifacts") or []:
            if parts := self.files(one):
                made.append(Artifact(artifact_id=str(one["id"]), name=str(one.get("title") or one["id"]), parts=parts))
        self.artifacts += made
        return made

    def _made(self, artifact: Artifact) -> TaskArtifactUpdateEvent:
        return TaskArtifactUpdateEvent(task_id=self.task_id, context_id=self.context_id, artifact=artifact,
                                       last_chunk=True)

    def waits(self) -> TaskStatusUpdateEvent:
        """The task waits for what `asks` says."""
        asks = self.asks or asked(None)
        said = self.display.say(APPROVE_THERE) if asks["kind"] == APPROVAL else asks["question"]
        return self.now(WAITING, said, asks)

    def now(self, state: TaskState, text: str = "", data: dict[str, Any] | None = None) -> TaskStatusUpdateEvent:
        self.state, self.passing = state, bool(data and data.get("kind") == PROGRESS)
        parts = [new_text_part(text)] if text else []
        parts += [new_data_part(data, JSON)] if data else []
        self.message = new_message(parts, context_id=self.context_id, task_id=self.task_id) if parts else None
        return TaskStatusUpdateEvent(task_id=self.task_id, context_id=self.context_id, status=self.status())

    def status(self) -> TaskStatus:
        status = TaskStatus(state=self.state, message=self.message)
        status.timestamp.FromNanoseconds(self.at or time.time_ns())
        return status

    def task(self) -> Task:
        return Task(id=self.task_id, context_id=self.context_id, status=self.status(), artifacts=self.artifacts)


def asked(value: Any) -> dict[str, Any]:
    """What the person is asked, from what the run waits with: a question, or an approval, whose details are for them
    alone. So is a question only they may answer (`for_themselves`)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {"question": value}
    if not isinstance(value, dict) or not value.get("question") or value.get("themselves"):
        return {"kind": APPROVAL}
    return {"kind": QUESTION, "question": str(value["question"]),
            "options": [str(o) for o in value.get("options") or []], "call_id": str(value.get("call_id") or "")}


def _figures(value: dict[str, Any]) -> Part:
    """The answer's figures as data: each under a name of its own, with units and sources beside them."""
    figures, units, refs = {}, {}, {}
    for one in value.get("figures") or []:
        field = re.sub(r"\[\d+\]", "", str(one["ref"])).rsplit(".", 1)[-1]
        name, n = field, 2
        while name in figures:
            name, n = f"{field}_{n}", n + 1
        figures[name], refs[name] = one["value"], one["ref"]
        if one.get("unit"):
            units[name] = one["unit"]
    data = {"kind": value.get("kind") or ANSWER, "figures": figures, "flags": value.get("flags") or [],
            "as_of": value.get("data_as_of")}
    part = new_data_part({k: v for k, v in data.items() if v not in (None, [], {})}, JSON)
    part.metadata.update({"units": units, "refs": refs})
    return part
