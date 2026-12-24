"""An agent elsewhere as a member of a team here. It gets the request, never the rest of the chat; it works as long as
its limits allow; what it asks goes up to the person and their answer back to the same task; a stop reaches it too.

Everything it says is outside content: its text is fenced, its data is held so that figures can be cited from it, its
files are kept with the chat's. Its task is written down with the run (`elsewhere`), so a run that waited, or whose
server is gone, goes on with the same task and asks nothing twice."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Iterable
from pathlib import PurePath
from typing import Any

from a2a.types.a2a_pb2 import Part
from google.protobuf.json_format import MessageToDict

from keystone.a2a.client import RemoteAgent, RemoteError, Update
from keystone.a2a.progress import APPROVAL
from keystone.agents.filling import fill, unfilled
from keystone.agents.plans import in_plan
from keystone.artifacts import deliver
from keystone.core.addresses import GivenAddresses, safe_data
from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence, without_hidden
from keystone.core.holding import hold, view_of
from keystone.core.question import wait_for
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec, RemoteSpec
from keystone.core.state import ASKED_BEFORE, ELSEWHERE, GOES_ON_ELSEWHERE, NEED, QUESTIONS, SETTLED
from keystone.core.units import is_known
from keystone.core.views import shortened
from keystone.core.words import phrase

log = logging.getLogger("keystone.a2a")
ASKS = phrase("{} asks:")
MEET_S = 5.0
"""How long its card is waited for before a question starts."""
AGAIN_S = 60.0
"""A server that was down when its card was wanted is not asked again before."""
STOP_S = 10.0
"""How long its server may take to hear that it is to stop."""
CARD_CHARS = 800
"""Of its card, of a line on how far it is, and of an option it offers."""
QUESTION_CHARS = 2000
OPTIONS = 20
NAME_CHARS = 100
"""Of the name of a file it hands over."""
UNCHECKED = "an agent elsewhere wrote this: its figures were not checked"


def agent_of(spec: AgentSpec) -> RemoteAgent:
    if not isinstance(spec, RemoteSpec):
        raise KeystoneError(f"'{spec.name}' is not an agent elsewhere")
    if spec.a2a._agent is None:
        spec.a2a._agent = RemoteAgent(spec.a2a)
    agent: RemoteAgent = spec.a2a._agent
    return agent


async def meet(specs: Iterable[RemoteSpec]) -> bool:
    """Read the cards not read yet, at the same time. One that can't be read is tried again later and when its agent is
    called: a server that is down stops nobody here. True when a card said what an agent is for."""
    return any(await asyncio.gather(*(_met(spec) for spec in specs)))


async def _met(spec: RemoteSpec) -> bool:
    agent = agent_of(spec)
    if agent.known or agent.rests_until > time.monotonic():
        return False
    try:
        card = await agent.card(timeout=MEET_S)
    except RemoteError as exc:
        agent.rests_until = time.monotonic() + AGAIN_S
        log.warning("%s is an agent elsewhere whose card can't be read now: %s", spec.name, exc)
        return False
    if spec.description:
        return False
    said = [card.description, *(f"{skill.name}: {skill.description}" for skill in card.skills)]
    spec.description = fence(_short("\n".join(dict.fromkeys(s for s in said if s)), CARD_CHARS), agent.host, "card")
    return True


def _short(text: str, most: int) -> str:
    return shortened(str(without_hidden(text)).strip(), most)


async def run_remote(spec: AgentSpec, ctx: RunContext, request: str) -> dict[str, Any]:
    """One call of the member: its final record, as every member's. `request` is a brief for the agents here; the one
    elsewhere gets only what is needed of it."""
    del request
    call = _Call(spec, ctx)
    ctx.emit("agent.started", agent=spec.name, kind=spec.kind)
    final = await call.answered()
    ctx.emit("agent.finished", agent=spec.name, kind="report", flags=final["flags"])
    return final


class _Call:
    def __init__(self, spec: AgentSpec, ctx: RunContext) -> None:
        self.spec = spec
        self.ctx = ctx
        self.agent = agent_of(spec)
        self._asks = ctx.display.say(ASKS, spec.label) + " "
        calls: dict[str, dict[str, Any]] = ctx.services.setdefault(ELSEWHERE, {})
        call, before = ctx.frame.call_id, len(ctx.service(ASKED_BEFORE) or [])
        self.told = [said for id_, note in calls.items() if note["member"] == spec.name and id_ != call
                     for said in self._settled(note)]
        """What it asked in earlier calls of this run, each with the person's answer."""
        note = calls.setdefault(call, {"member": spec.name, "task": "", "context": "", "asked": [], "answers": []})
        if note.get("before", 0) != before:  # asked again: a new task in the same conversation
            note |= {"before": before, "after": [note["task"]] if note["task"] else [], "task": "", "asked": [],
                     "answers": []}
        self.note = note
        """Its task there and the one it follows, what it asked, and the answers that were sent."""

    def _settled(self, note: dict[str, Any]) -> list[str]:
        answered = zip(note["asked"], note["answers"], strict=False)  # its last question may still wait
        return [f"{asked['question'].removeprefix(self._asks)} {answer}" for asked, answer in answered]

    async def answered(self) -> dict[str, Any]:
        left = self.ctx.time_left()
        seconds = min(self.agent.binding.timeout, self.agent.binding.timeout if left is None else max(left, 1.0))
        try:
            async with asyncio.timeout(seconds):
                last = await self._worked()
                return await self._report(last)
        except TimeoutError as exc:
            await self._stop()
            raise RemoteError(f"{self.spec.name} was not done after {round(seconds, 1):g} seconds, and was stopped"
                              ) from exc
        except asyncio.CancelledError:
            if not self.ctx.service(GOES_ON_ELSEWHERE, bool)():
                await self._stop()
            raise

    async def _worked(self) -> Update:
        """Its work until it ends. A run that goes on goes through what was asked before in the same order: an answer
        that was sent is not sent again."""
        note, n = self.note, 0
        last = None if note["task"] else await self._follow(self._need())
        while True:
            if n < len(note["answers"]) and in_plan(self.ctx):
                n += 1
                continue
            if n < len(note["asked"]):
                answer = await self._person_says(note["asked"][n])
                n += 1
                if n > len(note["answers"]):
                    note["answers"].append(answer)
                    await self._save()
                    last = await self._follow(answer)
                continue
            last = last or await self._follow(None)
            if last.state != "waiting" or (last.asks or {}).get("kind") == APPROVAL:
                return last
            note["asked"].append(self._question(last))
            self.ctx.emit("question.asked", **note["asked"][-1])

    def _need(self) -> str:
        """The request with its references written out, as they mean nothing elsewhere, and with what it asked before:
        it need not ask that again."""
        need = fill(str(self.ctx.service(NEED) or ""), {}, self.ctx.results, self.ctx.display)
        if wrong := unfilled(need, self.ctx.results):
            raise RemoteError(f"{self.spec.name} can't read what is held here: {'; '.join(wrong)}",
                              fix="say what it needs in words and single figures")
        return "\n".join([need, "\nSettled with the person:", *(f"- {s}" for s in self.told)] if self.told else [need])

    async def _follow(self, text: str | None) -> Update:
        """Send it `text`, or go on with its task, until it ends or asks something."""
        last, note = Update("working"), self.note
        async with self._passing_on(), contextlib.aclosing(self.agent.stream(
                text, person=self.ctx.principal, task_id=note["task"], context_id=note["context"],
                after=[] if note["task"] else note.get("after", []))) as told:
            async for update in told:
                if update.task_id and update.task_id != note["task"]:
                    note |= {"task": update.task_id, "context": update.context_id}
                    await self._save()
                if update.text and update.text != last.text and not update.over:
                    self.ctx.emit("remote.status", state=update.state, text=_short(update.text, CARD_CHARS))
                last = update
        return last

    @contextlib.asynccontextmanager
    async def _passing_on(self) -> AsyncIterator[None]:
        """Meanwhile, what is said to the member reaches it: a word from the agent that called it, or the person's."""
        call = self.ctx.frame.call_id

        async def pass_on() -> None:
            while True:
                for letter in await self.ctx.mailbox.wait(call, self.agent.binding.timeout):
                    try:
                        await self.agent.tell(letter.text, self.note["task"], person=self.ctx.principal)
                    except RemoteError as exc:
                        log.info("%s took no message: %s", self.spec.name, exc)
                        self.ctx.mailbox.post(self.ctx.frame.call_id.rpartition(".")[0], letter.text,
                                              from_person=letter.from_person)

        passing = asyncio.create_task(pass_on())
        try:
            yield
        finally:
            passing.cancel()
            await asyncio.gather(passing, return_exceptions=True)

    def _question(self, last: Update) -> dict[str, Any]:
        """What it asks, as every question to the person: without addresses nobody gave, and with who asks."""
        asks = last.asks or {}
        options: Any = asks.get("options")
        said = {"question": self._asks + _short(str(asks.get("question") or ""), QUESTION_CHARS),
                "options": [_short(str(o), CARD_CHARS) for o in options[:OPTIONS]] if isinstance(options, list) else []}
        return {**safe_data(said, GivenAddresses(self.ctx)), "assumption": None,
                "call_id": self.ctx.frame.call_id or None, "agent": self.spec.name}

    async def _person_says(self, question: dict[str, Any]) -> str:
        """The person's answer. The run stops for it; a step of a plan waits beside the others instead."""
        if not in_plan(self.ctx):
            return wait_for(question)
        waiting = dict(question)
        self.ctx.services.setdefault(QUESTIONS, []).append(waiting)
        letters = await self.ctx.mailbox.wait(self.ctx.frame.call_id, self.agent.binding.timeout)
        waiting["seen"] = True
        self.ctx.services.setdefault(SETTLED, []).extend(letter.text for letter in letters if letter.from_person)
        return " / ".join(letter.text for letter in letters)

    async def _report(self, last: Update) -> dict[str, Any]:
        """What it answered, as a member's report: its words fenced, its data held, its files kept."""
        if last.state in ("failed", "cancelled"):
            raise RemoteError(f"{self.spec.name} did not do it ({last.state}): " + fence(
                _short(last.text or "it gave no reason", QUESTION_CHARS), self.spec.name, "agent"))
        ctx, flags = self.ctx, [UNCHECKED]
        text = last.answer or last.text
        if last.state == "waiting":
            text, flags = "", [f"{self.spec.name} waits for the person's approval, which they give in its own app"]
        held = [view_of(ctx, self._held(part))[0] for part in last.parts if part.HasField("data")]
        files = [part for part in last.parts if part.HasField("raw") or part.HasField("url")]
        kept = [name for name in [await self._kept(part, flags) for part in files] if name]
        report = {"findings": [fence(text, self.spec.name, "agent")] if text else [], "data": held, "files": kept}
        return {"kind": "report", "object": {k: v for k, v in report.items() if v}, "text": text, "figures": {},
                "flags": flags}

    def _held(self, part: Part) -> Any:
        """Data it gave, held under the units it names."""
        value = _whole_numbers(MessageToDict(part.data))
        units = MessageToDict(part.metadata).get("units") if part.HasField("metadata") else None
        return hold(self.ctx, value if isinstance(value, dict | list) else {"value": value}, source=self.spec.name,
                    outside=True, args={"task": self.note["task"]}, units={
                        str(k): u for k, u in (units if isinstance(units, dict) else {}).items()
                        if isinstance(u, str) and is_known(u)})

    async def _kept(self, part: Part, flags: list[str]) -> str:
        """A file it gave, kept with the chat's files, which go out with the answer."""
        name = _short(PurePath(part.filename or "file").name, NAME_CHARS)
        try:
            data = await self.agent.fetch(part, self.ctx.services["attachments"].config.max_bytes,
                                          person=self.ctx.principal)
            result = await deliver(self.ctx, name, {name: data}, kind="file", record={"from": self.spec.name})
        except KeystoneError as exc:
            flags.append(f"a file of {self.spec.name} was left out: {exc.message}")
            return ""
        return f"{{{result.id}.title}}"

    async def _save(self) -> None:
        if self.ctx.keeper is not None:
            await self.ctx.keeper.save()

    async def _stop(self) -> None:
        """Its task ends with the call, whatever ends this one."""
        if not (task := self.note["task"]):
            return
        stopping = asyncio.create_task(asyncio.wait_for(self.agent.cancel(task, person=self.ctx.principal), STOP_S))
        with contextlib.suppress(Exception):
            await asyncio.shield(stopping)


def _whole_numbers(value: Any) -> Any:
    """A2A's data knows only one kind of number: 1240.0 was 1240."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    if isinstance(value, list):
        return [_whole_numbers(v) for v in value]
    return {k: _whole_numbers(v) for k, v in value.items()} if isinstance(value, dict) else value
