"""Evals against a running keystone server, over AG-UI, as any client asks it. What the server's events tell is less
than what is known in this process: not how many calls went to a model, and not which member called a tool."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

from keystone.core.errors import ConfigError, KeystoneError
from keystone.core.http import RETRY_STATUSES, client
from keystone.core.principal import ROLES_HEADER, USER_HEADER
from keystone.evals.cases import Case
from keystone.evals.config import TIMEOUT_S
from keystone.evals.conversation import Cited, Step, Turn, asked_member
from keystone.evals.recording import OWN
from keystone.evals.reviewing import PAGE, Fault
from keystone.evals.targets import Chat, file_bytes, nobody, what_waits
from keystone.models import ModelUnavailableError


class ServerError(KeystoneError):
    code = "evals.server"


class Server:
    """Agents behind `keystone serve`. `headers` sign in as an account made for tests; each run has a chat of its own,
    asked in as incognito and deleted afterwards."""

    def __init__(self, url: str, *, headers: Mapping[str, str] | None = None, agent: str | None = None,
                 timeout: float = TIMEOUT_S, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if httpx.URL(url).userinfo:  # the address stands in the results
            raise ConfigError("a server's address may not hold a password", fix="sign in with `headers`")
        self.url, self.headers, self.agent = url.rstrip("/"), dict(headers or {}), agent
        self.timeout, self.transport = timeout, transport

    def about(self) -> dict[str, Any]:
        return {"kind": "server", "name": self.url}

    def cannot(self, case: Case) -> str | None:
        needs = [n for n in ("results", "pages", "today", "remembers") if getattr(case, n)]
        ways = [e.path for e in case.expects if e.path is not None]
        needs += ["max_model_calls"] if any(w.max_model_calls is not None for w in ways) else []
        return f"`{needs[0]}` needs the project itself, not a server" if needs else None

    async def faults(self, most: int, *, sent_back: bool = False) -> list[Fault]:
        """The newest answers that were found wrong. `headers` must sign in somebody who may review."""
        found: list[Fault] = []
        async with client(base_url=self.url, timeout=self.timeout, transport=self.transport,
                          headers=self.headers) as http:
            after: str | None = None
            while len(found) < most:
                asked: dict[str, Any] = {"limit": min(PAGE, most - len(found)), "sent_back": sent_back}
                asked |= {"after": after} if after else {}
                page = _checked(await http.get("/review", params=asked))
                for one in page["answers"]:
                    found.append(Fault.model_validate(_checked(await http.get(f"/review/{one['code']}"))))
                if (after := page["next"]) is None:
                    break
        return found

    @asynccontextmanager
    async def chat(self, case: Case, folder: Path) -> AsyncIterator[Chat]:
        who = {USER_HEADER: nobody(), ROLES_HEADER: ",".join(case.person.roles)}  # `headers` sign in elsewhere
        async with client(base_url=self.url, timeout=self.timeout, transport=self.transport,
                          headers=who | self.headers) as http:
            thread = f"eval-{uuid.uuid4().hex}"
            for name in case.files:
                sent = await http.post(f"/threads/{thread}/attachments", params={"name": Path(name).name},
                                       content=file_bytes(case, folder, name))
                _checked(sent)
            chat = _ServerChat(http, case.agent or self.agent or await _first(http), thread)
            try:
                yield chat
            finally:
                await http.delete(f"/threads/{thread}")


def _checked(answer: httpx.Response) -> Any:
    if answer.is_error and answer.status_code not in RETRY_STATUSES:
        raise ServerError(f"the server answered {answer.status_code}: {answer.text[:300]}")
    return answer.raise_for_status().json()


async def _first(http: httpx.AsyncClient) -> str:
    return str(_checked(await http.get("/agents"))[0]["name"])


class _ServerChat:
    def __init__(self, http: httpx.AsyncClient, agent: str, thread: str) -> None:
        self.http, self.agent, self.thread = http, agent, thread

    async def ask(self, question: str) -> Turn:
        turn = await self._run(messages=[{"id": uuid.uuid4().hex, "role": "user", "content": question}])
        return turn.model_copy(update={"asked": question})

    async def answer(self, answers: Mapping[str, Any]) -> Turn:
        return await self._run(messages=[], resume=[
            {"interruptId": id_, "status": "resolved", "payload": value} for id_, value in answers.items()])

    async def _run(self, **asked: Any) -> Turn:
        body = {"threadId": self.thread, "runId": uuid.uuid4().hex, "state": {}, "tools": [], "context": [],
                "forwardedProps": {"incognito": True}, **asked}
        seen, started = _Events(), time.monotonic()
        async with self.http.stream("POST", f"/agents/{self.agent}", json=body) as answer:
            if answer.is_error:
                await answer.aread()
                _checked(answer)
            async for line in answer.aiter_lines():
                if line.startswith("data:"):
                    seen.read(json.loads(line[5:]), time.monotonic() - started)
        waiting = {w["id"]: w["value"] for w in
                   _checked(await self.http.get(f"/threads/{self.thread}/messages"))["waiting"]}
        return seen.turn(waiting, time.monotonic() - started)


class _Events:
    """The events of one run, read as they come."""

    def __init__(self) -> None:
        self.steps: dict[str, Step] = {}
        self.said: dict[str, str] = {}
        self.answer: dict[str, Any] = {}
        self.ended = False

    def read(self, event: dict[str, Any], now: float) -> None:
        kind, id_ = event.get("type"), str(event.get("toolCallId") or "")
        if kind == "RUN_ERROR":
            failed = ModelUnavailableError if event.get("code") == ModelUnavailableError.code else ServerError
            raise failed(f"the run failed: {event.get('message')}")
        if kind == "RUN_FINISHED":
            self.ended = True
        elif kind == "TOOL_CALL_START" and event["toolCallName"] not in OWN:
            self.steps[id_] = Step(kind="tool", name=event["toolCallName"], id=id_, start=now, ran=False)
        elif kind == "TOOL_CALL_ARGS":
            self.said[id_] = self.said.get(id_, "") + str(event.get("delta") or "")
        elif kind == "TOOL_CALL_RESULT" and id_ in self.steps:
            self._end(id_, now)
        elif kind == "CUSTOM":
            self._keystone(str(event.get("name")), event.get("value"), now)

    def _end(self, id_: str, now: float, **changes: Any) -> None:
        if (step := self.steps.get(id_)) is not None:
            self.steps[id_] = step.model_copy(update={"ran": True, "seconds": now - step.start, **changes})

    def _keystone(self, name: str, value: Any, now: float) -> None:
        if name == "keystone.answer":
            self.answer = value["data"]
        elif name.startswith("keystone.delegation."):
            step = asked_member(value.get("agent"), value.get("call_id"), value["data"], now)
            if name.endswith("finished"):
                self._end(step.id, now, failed=value["data"].get("status") == "failed")
            else:
                self.steps[step.id] = step

    def turn(self, waiting: dict[str, Any], seconds: float) -> Turn:
        if not self.ended:
            raise ServerError("the server's answer broke off")
        for id_, arguments in self.said.items():
            if id_ in self.steps:
                self.steps[id_].args = _arguments(arguments)
        asked, actions = what_waits(waiting)
        said = self.answer
        figures = [Cited(ref=f["ref"], value=f["value"], unit=f.get("unit")) for f in said.get("figures") or []]
        return Turn(text=said.get("text") or "", data=said.get("data") or {}, flags=said.get("flags") or [],
                    figures=figures, waiting=waiting, asked_back=asked, approvals=actions,
                    steps=list(self.steps.values()), seconds=seconds)


def _arguments(said: str) -> dict[str, Any]:
    try:
        found = json.loads(said)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}
