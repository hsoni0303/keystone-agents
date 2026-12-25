"""The tasks of a served agent, made of the server's own runs. A context is a chat of the person's and a task is a run
on it, started, followed, stopped and answered just as the AG-UI routes do it, so it goes on after a restart and on any
server.

A task's first run has the task's id; each reply it waited for begins another (`<task>-2`). A message to a task that
works answers the question it asks meanwhile, else steers it; one to a task that waits is the answer it waits for."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from a2a.types.a2a_pb2 import Message, Part, SendMessageRequest
from a2a.utils.errors import (
    ContentTypeNotSupportedError,
    InvalidParamsError,
    TaskNotCancelableError,
    TaskNotFoundError,
    UnsupportedOperationError,
)
from ag_ui.core import (
    CustomEvent,
    DocumentInputContent,
    EventType,
    InputContentDataSource,
    ResumeEntry,
    RunAgentInput,
    TextInputContent,
)
from google.protobuf.json_format import MessageToDict

from keystone.a2a.progress import APPROVAL, APPROVE_THERE, ENDED, OVER, STOPPED, WAITING, WORKING, TaskView, Told, asked
from keystone.a2a.records import Asker, TaskRecord
from keystone.core.answers import answer_id
from keystone.server.a2a.files import file_parts
from keystone.server.a2a.who import Call
from keystone.server.chat_state import public_chat, stop_waiting
from keystone.server.errors import checked_text, no_model
from keystone.server.files import keep_sent_files
from keystone.server.run import LAST
from keystone.server.runs import LOOK_S
from keystone.server.starting import own_question, run_input

if TYPE_CHECKING:
    from keystone.server.a2a.desk import Desk

CONTEXT_ID = re.compile(r"[A-Za-z0-9._~-]{1,128}")


class Tasks:
    """The tasks of one served agent."""

    def __init__(self, desk: Desk) -> None:
        self.desk = desk
        self.runs = desk.runs
        self.records = desk.records

    async def found(self, asker: Asker, task_id: str) -> TaskRecord:
        """The asker's task. Somebody else's is not there."""
        task = await self.records.get(asker, task_id)
        if task is None:
            raise TaskNotFoundError
        return task

    async def view(self, asker: Asker, task: TaskRecord) -> TaskView:
        """How the task stands, read from its last run's events; from its chat once those are dropped."""
        await self._follow_person(asker, task)
        thread = asker.thread(task.context_id)
        display = self.desk.keystone.display
        view = TaskView(task.id, task.context_id, label=self.desk.keystone.label, display=display,
                        files=lambda made: file_parts(self.desk, task, thread, made))
        run = await self.runs.get((thread, task.runs[-1]))
        if run is None:
            await self._from_chat(view, task, thread)
        else:
            for event in await self.runs.seen(run):
                view.read(event)
            if run.outcome and view.state not in OVER | {WAITING}:
                view.now(ENDED[run.outcome])
        if task.given_up and view.state not in OVER:
            view.now(ENDED["cancelled"], display.say(STOPPED))
        view.at = task.updated if view.state in OVER | {WAITING} else None
        return view

    async def _from_chat(self, view: TaskView, task: TaskRecord, thread: str) -> None:
        chat = await public_chat(self.desk.keystone, self.desk.agent, thread)
        kept = await self.runs.records.find(thread, task.runs[-1]) if self.runs.records is not None else None
        outcome = (kept.outcome if kept is not None else None) or task.ended
        text = next((m.content for m in chat["messages"] if m.id == answer_id(own_question(task.id).id)), None)
        if text is not None:
            view.answer({"text": text})
            view.now(ENDED["finished"])
        elif outcome == "waiting" and chat["waiting"]:
            for waits in chat["waiting"]:
                view.read(CustomEvent(type=EventType.CUSTOM, name="on_interrupt", value=waits["value"]))
            view.waits()
        else:
            view.now(ENDED.get(outcome or "", ENDED["cancelled"]) if outcome != "waiting" else ENDED["cancelled"])

    async def _follow_person(self, asker: Asker, task: TaskRecord) -> None:
        """The person may answer a waiting task in their own app: that run is the task's too."""
        if task.given_up:
            return
        thread = asker.thread(task.context_id)
        latest = await self.runs.latest(thread)
        if latest is None or latest.key[1] in task.runs:
            return
        last = await self.runs.get((thread, task.runs[-1]))
        if (last.outcome if last is not None else task.ended) != "waiting":
            return
        if await self.records.of_run(asker, latest.key[1]) is None:
            task.runs.append(latest.key[1])
            await self.records.put(asker, task)

    async def follow(self, asker: Asker, task: TaskRecord, view: TaskView) -> AsyncIterator[Told]:
        """What happens in the task from where `view` stands until it ends or waits. A run that goes on in another
        server is followed there."""
        key, last = (asker.thread(task.context_id), task.runs[-1]), 0.0
        while (run := await self.runs.get(key)) is not None:
            async for item in self.runs.follow(run, view.seen):
                if item is None:
                    continue
                for update in view.read(item[1]):
                    if view.passing and time.monotonic() - last < self.desk.config.status_seconds:
                        continue
                    last = time.monotonic() if view.passing else last
                    yield update
                if item[1].type in LAST:
                    return
            if (now := await self.runs.get(key)) is not None and now.outcome is not None and len(
                    await self.runs.seen(now)) <= view.seen:
                yield view.now(ENDED[now.outcome])
                return
            await asyncio.sleep(LOOK_S)

    async def send(self, call: Call, request: SendMessageRequest) -> tuple[TaskRecord, TaskView]:
        """Do what a message asks for; the task it is about, as it stands."""
        message = request.message
        push = None
        if request.configuration.HasField("task_push_notification_config"):
            push = self.desk.push_config(call.asker, MessageToDict(request.configuration.task_push_notification_config,
                                                                   preserving_proto_field_name=True))
        if not message.task_id:
            return await self._begin(call, message, push)
        task = await self.found(call.asker, message.task_id)
        if message.context_id and message.context_id != task.context_id:
            raise InvalidParamsError("the task belongs to another context")
        if push:
            task.push = [push]
            await self.records.put(call.asker, task)
        return await self._reply(call, task, message)

    async def _reply(self, call: Call, task: TaskRecord, message: Message) -> tuple[TaskRecord, TaskView]:
        view = await self.view(call.asker, task)
        if view.state in OVER:
            raise UnsupportedOperationError("the task is over: send a new message in the same context, without its id")
        text = checked_text(_text(message), self.desk.server.max_question_chars)
        if any(part.HasField("raw") for part in message.parts):
            raise UnsupportedOperationError("a file can't come with a reply: send it with a new message")
        if view.state == WAITING:
            await self._resume(call, task, text)
            return task, await self.view(call.asker, task)
        thread = call.asker.thread(task.context_id)
        if await self.desk.reach.steer(thread, text, (view.asks or {}).get("call_id") or None):
            return task, await self.view(call.asker, task)
        if (await self.view(call.asker, task)).state == WORKING:
            raise UnsupportedOperationError("the task takes no message now: send it when the task is over")
        return await self._reply(call, task, message)  # it ended, or began to wait, meanwhile

    async def _resume(self, call: Call, task: TaskRecord, text: str) -> None:
        """Answer the first question the task waits with. An approval is the person's own to give."""
        chat = await public_chat(self.desk.keystone, self.desk.agent, call.asker.thread(task.context_id))
        waits = next((w for w in chat["waiting"] if asked(w["value"])["kind"] != APPROVAL), None)
        if waits is None:
            raise UnsupportedOperationError(self.desk.keystone.display.say(APPROVE_THERE) if chat["waiting"] else
                                            "the question was answered already")
        run_id = f"{task.id}-{len(task.runs) + 1}"
        task.runs.append(run_id)
        await self.records.put(call.asker, task)
        try:
            await self._start(call, run_input(call.asker.chat(task.context_id), run_id, resume=[
                ResumeEntry(interrupt_id=waits["id"], status="resolved", payload=text)]))
        except BaseException:
            task.runs.remove(run_id)
            await self.records.put(call.asker, task)
            raise

    async def _begin(self, call: Call, message: Message, push: dict[str, Any] | None) -> tuple[TaskRecord, TaskView]:
        context_id = message.context_id or uuid.uuid4().hex
        if not CONTEXT_ID.fullmatch(context_id):
            raise InvalidParamsError("a context id has up to 128 letters, digits and . _ ~ -")
        await self.desk.chats.refuse_deleted(call.principal, call.asker.chat(context_id))
        task_id = uuid.uuid4().hex
        content = [TextInputContent(type="text", text=_text(message)), *map(_attached, (
            part for part in message.parts if part.HasField("raw")))]
        question = await keep_sent_files(self.desk.app, self.desk.agent, call.principal, run_input(
            call.asker.chat(context_id), task_id, own_question(task_id, content)))
        checked_text(str(question.messages[-1].content), self.desk.server.max_question_chars)
        for other in await self.records.all(call.asker, context_id):  # one question at a time in a chat
            if (await self.view(call.asker, other)).state == WAITING:
                await self._give_up(call.asker, other)
        task = TaskRecord(task_id, context_id, [task_id], call.base, [push] if push else [])
        await self.records.put(call.asker, task)
        try:
            await self._start(call, question)
        except BaseException:
            await self.records.drop(call.asker, task_id)
            raise
        return task, await self.view(call.asker, task)

    async def _start(self, call: Call, question: RunAgentInput) -> None:
        desk = self.desk
        if await desk.keystone.model_down(desk.agent):
            raise no_model()
        await desk.starts.asked(desk.agent, call.principal, question)

    async def cancel(self, call: Call, task: TaskRecord) -> TaskView:
        view = await self.view(call.asker, task)
        if view.state in OVER:
            raise TaskNotCancelableError
        if view.state == WAITING:
            await self._give_up(call.asker, task)
        else:
            await self.desk.reach.cancel((call.asker.thread(task.context_id), task.runs[-1]))
        if (now := await self.view(call.asker, task)).state not in OVER:
            raise TaskNotCancelableError("the task could not be stopped; try again shortly")
        return now

    async def _give_up(self, asker: Asker, task: TaskRecord) -> None:
        """Nobody answers what the task waits with."""
        task.given_up = True
        await self.records.put(asker, task)
        await stop_waiting(self.desk.keystone, self.desk.agent, asker.thread(task.context_id))


def _text(message: Message) -> str:
    """What a message says: its texts, and data as JSON. An address of a file is not opened for anybody."""
    said = []
    for part in message.parts:
        if part.HasField("url"):
            raise ContentTypeNotSupportedError("files are taken as bytes, not as addresses: send the file itself")
        if part.HasField("text"):
            said.append(part.text)
        elif part.HasField("data"):
            said.append(json.dumps(MessageToDict(part.data), ensure_ascii=False))
    return "\n\n".join(said).strip()


def _attached(part: Part) -> DocumentInputContent:
    return DocumentInputContent(type="document", metadata={"filename": part.filename or "file"},
                                source=InputContentDataSource(type="data", value=base64.b64encode(part.raw).decode(),
                                                              mime_type=part.media_type or "application/octet-stream"))
