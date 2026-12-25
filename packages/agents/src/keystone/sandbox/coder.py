"""The coding agent. smolagents runs the loop here, on the host: ask the model for code, run it, go on until there is an
answer. The code itself only ever runs in the sandbox (`Session`), and what it hands in is judged by code (`Contract`,
`doubts`), not by the model.

The model sends each step as a call of one tool, `python`, which it must call. Code asked for as a block of text gets
lost: a model trained to call tools often starts its own tool-call format there, and a server that was told of no tool
drops what follows. The conversation is kept as it happened, each call with the model's reasoning and its result, so the
model goes on from what it worked out."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.constants import TAG_NOSTREAM
from pydantic import BaseModel, Field
from smolagents import ActionStep, CodeAgent, LogLevel, Model
from smolagents.agents import EMPTY_PROMPT_TEMPLATES
from smolagents.local_python_executor import CodeOutput, PythonExecutor
from smolagents.models import ChatMessage, MessageRole

from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence, without_hidden
from keystone.core.reconcile import same
from keystone.core.units import is_number
from keystone.models import adapt
from keystone.models.failures import is_choice_refused
from keystone.sandbox.brief import first_look, system_prompt
from keystone.sandbox.contract import NOTES, Contract, Working, doubts, looks_empty
from keystone.sandbox.flow import Step, typed_numbers
from keystone.sandbox.sensitivity import undecisive
from keystone.sandbox.session import Session, StepResult

T = TypeVar("T")
PYTHON: dict[str, Any] = {"type": "function", "function": {
    "name": "python", "description": "Runs Python in the sandbox and returns what it printed and the value of its last "
                                     "line. The task ends when the code calls final_answer(...).",
    "parameters": {"type": "object", "required": ["code"], "properties": {
        "code": {"type": "string", "description": "This step's code."}}}}}
HAND_IN_AT = 3
"""Steps left when the model is told to hand in: one to do it, and two to put right what is refused."""
HAND_IN_TIME, LAST_START = 0.75, 0.9
"""The share of the sandbox's time after which the model is told to hand in, and after which no step starts."""
DOING_CHARS = 160
NO_CODE = "Nothing ran: the reply had no code. Call the tool python with this step's code."
_BLOCK = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)\n?```", re.DOTALL | re.IGNORECASE)


class Outcome(BaseModel):
    """How a task ended: an answer in the shape asked for with what is in doubt about it, or why there is none."""

    answer: dict[str, Any] | None = None
    notes: list[str] = Field(default_factory=list)
    doubts: list[str] = Field(default_factory=list)
    steps: int = 0
    why: str | None = None


def doing_of(code: str) -> str:
    """What a step does, from the comment its code opens with; empty when it opens with none."""
    first = next((line.strip() for line in code.splitlines() if line.strip()), "")
    return str(without_hidden(first.lstrip("# ")))[:DOING_CHARS] if first.startswith("#") else ""


def _written(value: Any) -> str:
    return f"{value:g}" if is_number(value) else str(value)


def _exact(value: Any) -> str:
    return f"{value:.12g}" if is_number(value) else str(value)


def _agree(worked_out: Any, typed: Any) -> bool:
    """Whether a figure the code works out is the one that was typed, as closely as that was."""
    return same(worked_out, typed) if is_number(worked_out) and is_number(typed) else bool(worked_out == typed)


def _again(why: list[str]) -> str:
    return ("The answer is not accepted yet:\n- " + "\n- ".join(why) + "\nEvery name is still there: put right only "
            "what this is about, look at the result, and hand it in again. If the answer is right as it is, hand in "
            f"the same one and say why in {NOTES}.")


class _Host:
    """Lets the thread smolagents works in wait for things done on the server's event loop."""

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._waiting: Future[Any] | None = None
        self._closed = False
        self._lock = threading.Lock()

    def wait(self, work: Coroutine[Any, Any, T]) -> T:
        with self._lock:
            if self._closed:
                work.close()
                raise KeystoneError("the task was stopped")
            waiting = asyncio.run_coroutine_threadsafe(work, self.loop)
            self._waiting = waiting
        return waiting.result()

    def close(self) -> None:
        """End what the thread waits for; it can start nothing more."""
        with self._lock:
            self._closed = True
            if self._waiting is not None:
                self._waiting.cancel()


def code_of(reply: AIMessage) -> tuple[AIMessage, str | None]:
    """A reply as it goes into the conversation, with one call however many it made, and its code. From a model that
    can't be made to call a tool, the first block of code in its text."""
    calls = [c for c in reply.tool_calls if c["name"] == "python" and isinstance(c["args"].get("code"), str)]
    if calls:
        code = "\n\n".join(c["args"]["code"] for c in calls)
        one = {"name": "python", "args": {"code": code}, "id": calls[0]["id"] or "step", "type": "tool_call"}
        return reply.model_copy(update={"tool_calls": [one], "invalid_tool_calls": []}), code
    found = _BLOCK.search(reply.text)
    said = reply.text[:found.end()] if found else reply.text
    return AIMessage(said, additional_kwargs=reply.additional_kwargs), found[1] if found else None


class _ChatModel(Model):  # type: ignore[misc]
    """Has smolagents' loop ask the model through `Coder`, which keeps the conversation itself: smolagents' own copy of
    it is text only."""

    def __init__(self, coder: Coder) -> None:
        super().__init__(model_id="keystone")
        self.coder = coder

    def generate(self, messages: list[ChatMessage], stop_sequences: list[str] | None = None, **_: Any) -> ChatMessage:
        self.coder.do(self.coder.ask())
        return ChatMessage(role=MessageRole.ASSISTANT, content="```python\n...\n```")


class _Steps(PythonExecutor):  # type: ignore[misc]
    """Runs the code of the last call in the sandbox, in place of smolagents' own interpreter."""

    def __init__(self, coder: Coder) -> None:
        self.coder = coder

    def send_tools(self, tools: dict[str, Any]) -> None:
        """The sandbox has its own functions."""

    def send_variables(self, variables: dict[str, Any]) -> None:
        """Inputs are staged as files."""

    def __call__(self, code_action: str) -> CodeOutput:
        self.coder.do(self.coder.step())
        return CodeOutput(output=None, logs="", is_final_answer=self.coder.outcome.answer is not None)


class Coder:
    """One task: the model, the sandbox session, and what the answer must look like."""

    def __init__(self, session: Session, contract: Contract, model: BaseChatModel, *, allowed: set[float],
                 ask: Callable[[Callable[[], Awaitable[AIMessage]]], Awaitable[AIMessage]], seconds: float,
                 stopped: Callable[[], bool] = lambda: False,
                 tell: Callable[..., object] = lambda event, **data: None) -> None:
        self.session = session
        self.contract = contract
        self._unforced = model.bind_tools([PYTHON], tool_choice="auto")
        self.model = model.bind_tools([PYTHON], tool_choice="python") if session.config.force_tool else self._unforced
        self.allowed = allowed
        self.call = ask
        self.stopped = stopped
        self.tell = tell
        self.seconds = seconds
        self._began = time.monotonic()
        self._late = 0
        self.outcome = Outcome()
        self.messages: list[BaseMessage] = []
        self._host = _Host()
        self._failed: BaseException | None = None
        self._code: str | None = None
        self._steps: list[Step] = []
        self._asked_again = False
        self._ran = 0.0
        self._settings: list[str] = []
        self._copied: dict[str, Any] = {}
        self._compared = False
        self._last = ""

    async def run(self, task: str) -> Outcome:
        """Work on the task until the answer is accepted, the steps run out, or the person wants the answer now."""
        self._began = time.monotonic()
        rules = system_prompt(self.session.show_rows, self.session.config.step_s)
        self.messages = [SystemMessage(rules), HumanMessage(task)]
        if self.session.inputs:
            code = first_look(self.session.inputs)
            call = {"name": "python", "args": {"code": code}, "id": "inputs", "type": "tool_call"}
            self.messages += [AIMessage("", tool_calls=[call]),
                              ToolMessage(self._shown(await self.session.look(code)), tool_call_id="inputs")]
        pool = ThreadPoolExecutor(1, thread_name_prefix="keystone-coder")
        try:
            await asyncio.get_running_loop().run_in_executor(pool, copy_context().run, self._loop)
        finally:
            self._host.close()
            pool.shutdown(wait=False)
        return self.outcome

    def _loop(self) -> None:
        most = self.session.config.max_steps
        agent = CodeAgent(tools=[], model=_ChatModel(self), executor=_Steps(self), code_block_tags="markdown",
                          max_steps=most + 1, prompt_templates=EMPTY_PROMPT_TEMPLATES, verbosity_level=LogLevel.OFF)
        for made in agent.run("data task", stream=True):
            if self._failed is not None:
                raise self._failed
            if not isinstance(made, ActionStep):
                continue
            if self.outcome.answer is not None:
                return
            if self.stopped():
                self.outcome.why = "it was stopped before it had an answer"
                return
            if self.outcome.steps >= most:
                self.outcome.why = f"it had no answer after {most} steps. The last one: {self._last}"
                return
            if self._used() >= LAST_START:
                self.outcome.why = (f"it had no answer when its time was over, after {self.outcome.steps} steps. The "
                                    f"last one: {self._last}")
                return

    def do(self, work: Coroutine[Any, Any, None]) -> None:
        """Have the event loop do `work` for smolagents' thread. A fault here is ours or the server's, not the code's:
        it ends the task, where smolagents would tell the model and go on."""
        try:
            self._host.wait(work)
        except BaseException as exc:
            self._failed = exc
            raise

    async def ask(self) -> None:
        def reply_of() -> Awaitable[AIMessage]:
            return self.model.ainvoke(self.messages, config={"tags": [TAG_NOSTREAM]})

        try:
            reply = await self.call(reply_of)
        except Exception as exc:
            if self.model is self._unforced or not is_choice_refused(exc):
                raise
            self.model = self._unforced  # some models can't be made to call a tool: from now on it is only asked to
            reply = await self.call(reply_of)
        said, self._code = code_of(adapt(reply, {"python": {}}))
        self.messages.append(said)

    async def step(self) -> None:
        """Run the code of the last reply and put what came of it in the conversation."""
        self.outcome.steps += 1
        code, ok = self._code, False
        if code is None:
            shown = NO_CODE
        else:
            self.tell("task.step_started", step=self.outcome.steps, doing=doing_of(code))
            began = time.monotonic()
            done = await self.session.run(code)
            self._ran += time.monotonic() - began
            self._late = self._late + 1 if done.late else 0
            if done.lost:
                self._steps.clear()
            if not done.gone:
                self._steps.append(Step(code, finished=done.error is None))
            shown = self._shown(done) if done.answer is None else await self._judge(done.answer)
            ok = done.error is None
        self._last = shown
        shown += self._slow() + self._budget()
        call = self.messages[-1]
        called = isinstance(call, AIMessage) and call.tool_calls
        self.messages.append(ToolMessage(shown, tool_call_id=called[0]["id"]) if called else HumanMessage(shown))
        self.tell("task.step", step=self.outcome.steps, ok=ok)

    def _used(self) -> float:
        return (time.monotonic() - self._began) / self.seconds

    def _slow(self) -> str:
        """What a step that ran out of time is told: tried again as it was, it runs out of time again."""
        if not self._late:
            return ""
        limit = self.session.config.step_s
        row = (f"{self._late} steps in a row have now run out of time, {self._late * limit} seconds in all: the "
               "same work in pieces of a similar size will too. ") if self._late > 1 else ""
        return (f"\n{row}A step has {limit} seconds. Change the approach: do less in one step and keep each result "
                "under a name, use a faster method, or give the solver a limit, as in pulp.HiGHS(msg=False, timeLimit="
                f"{max(1, limit // 2)}), and say in {NOTES} if its answer may not be the best there is.")

    def _budget(self) -> str:
        """A model that isn't told its time is ending goes on until it is cut off, and all it did is lost."""
        left = self.session.config.max_steps - self.outcome.steps
        if self.outcome.answer is not None or (left > HAND_IN_AT and self._used() < HAND_IN_TIME):
            return ""
        short = f"{left} more steps" if left <= HAND_IN_AT else \
            f"about {max(1, round((LAST_START - self._used()) * self.seconds / 60))} more minutes"
        return (f"\n[There is room for {short}. Hand in the answer now, from what you have: without final_answer all "
                "of it is lost.]")

    def _shown(self, done: StepResult) -> str:
        parts = [done.note, done.logs.strip(), done.output or "",
                 f"The step failed: {done.error}" if done.error else ""]
        text = "\n".join(p for p in parts if p) or "The step printed nothing."
        return fence(text, "the code", "output") if any(i.outside for i in self.session.inputs.values()) else text

    async def _typed(self) -> list[str]:
        """The numbers in the code that no source gives and that the answer may rest on: how many rows it was given is
        no such number. Each is tried where running the code again takes little of the time left."""
        known = self.allowed | {float(len(given.rows)) for given in self.session.inputs.values()}
        typed = typed_numbers(self._steps, known)
        self._settings = []
        left = self.seconds * (1 - self._used())
        if typed and self._ran < self.session.config.step_s and self._ran * (1 + 2 * len(typed)) < left / 2:
            self._settings = await undecisive(self.session, self._steps, typed, known)
        return [n for n in typed if n not in self._settings]

    async def _judge(self, handed_in: dict[str, Any]) -> str:
        answer, working, wrong = Working.split(handed_in)
        wrong += self.contract.problems(answer, self.session.config.max_rows)
        if wrong:
            return "The answer was not accepted:\n- " + "\n- ".join(wrong)
        used = {name: self.session.inputs[name] for name in sorted(self.session.opened)}
        typed = await self._typed()
        own, data = doubts(answer, used, typed)
        empty = ["it has no rows, or only zeros: look at what the code worked out before you hand it in"] \
            if looks_empty(answer) else []
        if (own or empty) and not self._asked_again:
            self._asked_again = True
            self._copied = {name: value for name, value in answer.items() if _written(value) in typed}
            return _again([*own, *empty])
        moved = [f"{name} was {_exact(before)} when you typed it, and is {_exact(answer.get(name))} now that the "
                 "code works it out" for name, before in self._copied.items() if not _agree(answer.get(name), before)]
        if moved and not self._compared:
            self._compared = True
            return _again([*moved, "one of the two is wrong, or what it is read from has changed since: find out "
                                   "which"])
        own += moved
        self.outcome.answer = self.contract.tidy(answer)
        self.outcome.notes = working.lines()
        if self._settings:
            self.outcome.notes.append(f"{', '.join(self._settings)} in the code is a setting of the method: with half "
                                      "of it and twice as much the answer is the same")
        if self.session.changed:
            self.outcome.notes.append(f"{', '.join(self.session.changed)} came out different when a sandbox had failed "
                                      "and the steps were run again: this code does not give the same twice")
        self.outcome.doubts = [*own, *data]
        return "Accepted."
