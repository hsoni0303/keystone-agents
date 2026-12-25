"""One served agent as A2A sees it: what its routes share, and what happens when one of its runs ends."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from a2a.types.a2a_pb2 import AgentCard
from a2a.utils.errors import InvalidParamsError, PushNotificationNotSupportedError
from fastapi import FastAPI, Request

from keystone.a2a.card import agent_card
from keystone.a2a.config import A2AConfig
from keystone.a2a.push import Push, may_push
from keystone.a2a.records import Asker, TaskRecord, TaskRecords, asker_of
from keystone.core.background import Background
from keystone.server.a2a.tasks import Tasks
from keystone.server.chats import Chats
from keystone.server.config import ServerConfig
from keystone.server.reaching import Reach
from keystone.server.run import Run, log
from keystone.server.runs import RunRegistry
from keystone.server.starting import Starts

if TYPE_CHECKING:
    from keystone.agents import Keystone

MOST_PUSHES = 5
"""Addresses one task may tell of its end."""


@dataclass
class Desk:
    app: FastAPI
    keystone: Keystone
    agent: str
    config: A2AConfig
    server: ServerConfig
    runs: RunRegistry
    starts: Starts
    reach: Reach
    chats: Chats
    push: Push
    _telling: Background = field(default_factory=Background)

    def __post_init__(self) -> None:
        self.records = TaskRecords(lambda: self.keystone.builder.store)
        self.tasks = Tasks(self)
        self.runs.on_done.append(self.ended)
        self.chats.on_delete.append(self.forget)

    def base(self, request: Request) -> str:
        """Where the agent is served, as this caller reaches it."""
        return (self.config.url or f"{request.url.scheme}://{request.url.netloc}").rstrip("/") + self.config.path(
            self.agent)

    def card(self, request: Request) -> AgentCard:
        return agent_card(self.config, self.agent, label=self.keystone.label(self.agent),
                          description=self.keystone.agent(self.agent).description, url=self.base(request),
                          reads_files=self.keystone.reads_files(self.agent))

    def push_urls(self, asker: Asker) -> list[str]:
        caller = self.config.callers.get(asker.caller)
        return caller.push_urls if caller is not None else []

    def push_config(self, asker: Asker, given: dict[str, Any]) -> dict[str, Any]:
        """Where a caller wants the end of a task sent to, once that is an address the project allows it."""
        allowed = self.push_urls(asker)
        if not allowed:
            raise PushNotificationNotSupportedError("no address is allowed for your app (a2a.callers.<name>.push_urls)")
        if not may_push(str(given.get("url") or ""), allowed):
            raise InvalidParamsError("the address to notify is not one this server allows your app")
        return {"id": given.get("id") or uuid.uuid4().hex, "url": given["url"]} | {
            k: given[k] for k in ("token", "authentication") if given.get(k)}

    async def ended(self, run: Run) -> None:
        """A run of this agent ended, or waits. What goes wrong here is no matter of the run's."""
        found = asker_of(run.key[0])
        if found is None or found[0].agent != self.agent:
            return
        try:
            await self._note(*found, run)
        except Exception:
            log.exception("the end of a task could not be noted")

    async def _note(self, asker: Asker, context_id: str, run: Run) -> None:
        """The end is written down with the task, and the task's caller told."""
        task = await self.records.of_run(asker, run.key[1]) or await self._waiting(asker, context_id)
        if task is None:
            return
        view = await self.tasks.view(asker, task)
        if run.key[1] != task.runs[-1]:
            return
        task.ended = run.outcome
        await self.records.put(asker, task)
        for config in task.push if not task.given_up else ():
            self._telling.start(self._tell(asker, config, view.task()))

    async def _waiting(self, asker: Asker, context_id: str) -> TaskRecord | None:
        """The task of this context that waited when the person did something in the chat themselves."""
        return next((t for t in await self.records.all(asker, context_id) if t.ended == "waiting"), None)

    async def forget(self, thread: str) -> None:
        """The person deleted a chat: its tasks go with it."""
        found = asker_of(thread)
        if found is not None and found[0].agent == self.agent:
            for task in await self.records.all(*found):
                await self.records.drop(found[0], task.id)

    async def _tell(self, asker: Asker, config: dict[str, Any], task: Any) -> None:
        if not may_push(config["url"], self.push_urls(asker)):  # what is allowed may have changed since
            log.warning("%s may not be told of tasks there any more", asker.caller)
            return
        await self.push.send(config, task)

    async def stop(self) -> None:
        await self._telling.settled()
