"""AG-UI for keystone runs, on LangGraph's AG-UI adapter (`ag-ui-langgraph`). The adapter translates the graph's
stream; keystone adds what a checked answer needs:

- the run gets keystone's run context (who asks, held results, the pack), not a dict built from the config;
- the model's own text is never streamed: it is an unchecked draft whose figures are still references. The person
  sees the answer once the checks passed, as one assistant message rendered by code, plus `keystone.answer`;
- keystone's events (delegations, plans, held results, check refusals, steers) arrive as `CUSTOM` events named
  `keystone.<type>`;
- state snapshots leave out keystone's internal keys (held results, drafts), and the message snapshot is the chat as
  the person sees it: each question and its checked answer;
- only the person's own messages from the client are taken into the run;
- a run that waits on the person (`ask_user`, an approval) ends paused; the client resumes it with
  `RunAgentInput.resume` or the older `forwardedProps.command.resume`, and a text answer is kept as settled, as
  `Keystone.resume` does;
- a run whose server stopped goes on from what is kept of it (`carry_on`), after the events its client has seen.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from weakref import WeakKeyDictionary

from ag_ui.core import (
    BaseEvent,
    EventType,
    MessagesSnapshotEvent,
    RunAgentInput,
    RunFinishedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallEndEvent,
)
from ag_ui_langgraph import LangGraphAgent
from langchain_core.messages import AIMessageChunk, BaseMessage, HumanMessage
from langgraph.types import Command

from keystone.agents.unattended import asked_alone
from keystone.channels import HAND_ON_TO, HANDED_ON
from keystone.core.answers import answer_id
from keystone.core.depth import DEPTH
from keystone.core.errors import TooLongAgoError
from keystone.core.events import Event, subscribe
from keystone.core.mailbox import Letter
from keystone.core.principal import ANONYMOUS, Principal, thread_key
from keystone.core.question import NO_SAID, actions_of
from keystone.core.references import resolve
from keystone.core.results import Results
from keystone.core.state import ASKED_AS, BY_AGENT, FINAL, GO_AHEAD, GOES_ON_ELSEWHERE, MOST_STEPS, SPOKEN, STILL_OURS
from keystone.core.units import TIME_KINDS, is_number, kind_of
from keystone.own_agents.messages import MESSAGE, message_of
from keystone.server.chat_state import (
    AT,
    asks_incognito,
    chat_messages,
    depth_asked,
    goes_ahead,
    resume_answers,
    stop_waiting,
    waits_for,
)
from keystone.server.run import as_custom, run_failed
from keystone.tools.screen import screen_of
from keystone.voice import asked_aloud

if TYPE_CHECKING:
    from keystone.agents import Keystone

INTERNAL = ("keystone_", "messages")
DRAFT_TEXT = frozenset({EventType.TEXT_MESSAGE_START, EventType.TEXT_MESSAGE_CONTENT, EventType.TEXT_MESSAGE_END,
                        EventType.TEXT_MESSAGE_CHUNK, EventType.MESSAGES_SNAPSHOT,
                        *(e for e in EventType if e.name.startswith(("REASONING_", "THINKING_")))})
"""What a model writes before its answer is checked, its reasoning included: a client gets the checked answer."""
STEPS = frozenset({EventType.STEP_STARTED, EventType.STEP_FINISHED})


class SchemaFree:
    """A compiled graph whose config and context have no keys for a client: keystone's run context is a live object, not
    JSON."""

    def __init__(self, graph: Any) -> None:
        self._graph = graph

    def __getattr__(self, name: str) -> Any:
        return getattr(self._graph, name)

    def get_config_jsonschema(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"properties": {}}

    get_context_jsonschema = get_config_jsonschema


_SCHEMA_KEYS: WeakKeyDictionary[Any, Any] = WeakKeyDictionary()
"""What the adapter reads from a graph's schemas: the same for each question, and slow to make."""


def _public(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: v for k, v in value.items() if not str(k).startswith(INTERNAL)}
    return value


def cited(final: dict[str, Any], results: Results) -> list[dict[str, Any]]:
    """The numbers and dates an answer rests on, as they are held and as they read in its text."""
    outside = final.get("outside") or []
    found = {ref: resolve(ref, results) for ref in final.get("figures") or {} if ref not in outside}
    return [{"ref": ref, "value": f.value, "unit": f.unit, "reads": final["figures"][ref], "meaning": f.meaning}
            for ref, f in found.items() if f is not None and (is_number(f.value) or kind_of(f.unit) in TIME_KINDS)]


def open_parts(events: Sequence[BaseEvent]) -> Iterator[BaseEvent]:
    """The ends of what a run cut short had begun: clients refuse a run that ends with a tool call or a step open."""
    calls: dict[str, None] = {}
    steps: dict[str, None] = {}
    for event in events:
        if event.type == EventType.TOOL_CALL_START:
            calls[event.tool_call_id] = None  # type: ignore[attr-defined]
        elif event.type == EventType.TOOL_CALL_END:
            calls.pop(event.tool_call_id, None)  # type: ignore[attr-defined]
        elif event.type == EventType.STEP_STARTED:
            steps[event.step_name] = None  # type: ignore[attr-defined]
        elif event.type == EventType.STEP_FINISHED:
            steps.pop(event.step_name, None)  # type: ignore[attr-defined]
    yield from (ToolCallEndEvent(type=EventType.TOOL_CALL_END, tool_call_id=call) for call in calls)
    yield from (StepFinishedEvent(type=EventType.STEP_FINISHED, step_name=step) for step in steps)


def _parts(event: Any) -> Iterator[Any]:
    """A piece of a model's message as the adapter reads one: a call's name, or some of its arguments, and nothing
    else. It takes one of these from each piece and drops the rest; some servers (vLLM) send several together, and the
    last ones with the finish."""
    chunk = (event.get("data") or {}).get("chunk") if event.get("event") == "on_chat_model_stream" else None
    pieces = getattr(chunk, "tool_call_chunks", None)
    if not isinstance(chunk, AIMessageChunk) or not pieces:
        yield event
        return
    content: Any = chunk.content
    for piece in pieces:
        split = [{**piece, "args": ""}, {**piece, "name": None, "id": None}] if piece.get("name") else [piece]
        for one in split:
            if one.get("name") or one.get("args"):
                part = chunk.model_copy(update={"tool_call_chunks": [one], "content": content, "response_metadata": {},
                                                "usage_metadata": None})
                content = ""
                yield {**event, "data": {**event["data"], "chunk": part}}
    yield {**event, "data": {**event["data"], "chunk": chunk.model_copy(update={"tool_call_chunks": [],
                                                                                "content": ""})}}


def _pauses(event: Any) -> bool:
    """Whether a piece says nothing. The adapter takes one for the end of a call, which comes with the message's."""
    chunk = (event.get("data") or {}).get("chunk") if event.get("event") == "on_chat_model_stream" else None
    return isinstance(chunk, AIMessageChunk) and not (
        chunk.content or chunk.tool_call_chunks or chunk.additional_kwargs or chunk.usage_metadata
        or chunk.response_metadata.get("finish_reason"))


def asked_by_agent(input: RunAgentInput) -> bool:
    """Whether an agent wrote this question, in a thread it opened."""
    return bool(input.messages) and getattr(input.messages[-1], "name", None) == BY_AGENT


def _no_to(asked: Any) -> Any:
    actions = actions_of(asked)
    return {"decisions": [{"type": "reject"} for _ in actions]} if actions else NO_SAID


def _op_path(op: Any) -> str:
    return str(op.get("path", "") if isinstance(op, dict) else getattr(op, "path", ""))


def _public_thread(event: BaseEvent, thread_id: str) -> BaseEvent:
    return event.model_copy(update={"thread_id": thread_id}) if hasattr(event, "thread_id") else event


class KeystoneAGUIAgent(LangGraphAgent):  # type: ignore[misc]  # the adapter ships no types
    """One keystone entry agent served over AG-UI, for one person."""

    def __init__(self, *, keystone: Keystone, agent: str, principal: Principal = ANONYMOUS,
                 description: str | None = None, interrupt_outcome: bool = False) -> None:
        super().__init__(name=agent, graph=cast(Any, SchemaFree(keystone.compile(agent))), description=description,
                         config={"recursion_limit": MOST_STEPS}, emit_raw_events=False,
                         emit_interrupt_outcome=interrupt_outcome)
        self.keystone = keystone
        self.principal = principal
        self.ctx: Any = None
        self._last_state: Any = None
        self._failure: Exception | None = None
        self.gone: Callable[[], bool] = bool
        """Whether another server goes on with the run by now."""
        self.ours: Callable[[], Awaitable[bool]] | None = None
        """The same, asked of the database: whether this one still has it."""
        self.incognito = False
        """The chat was asked in as incognito before: this question is so too."""
        self._slot: str | None = None
        """The step whose model writes the piece that is read now."""
        self._goes_on = False
        """The graph goes on from its checkpoint and takes no input."""

    def clone(self) -> KeystoneAGUIAgent:
        return type(self)(keystone=self.keystone, agent=self.name, principal=self.principal,
                          description=self.description, interrupt_outcome=self.emit_interrupt_outcome)

    def get_schema_keys(self, config: Any) -> Any:
        graph = self.graph._graph
        if graph not in _SCHEMA_KEYS:
            _SCHEMA_KEYS[graph] = super().get_schema_keys(config)
        return _SCHEMA_KEYS[graph]

    def _use(self, graph: Any, input: RunAgentInput) -> None:
        """Work with the version of the agent that the run began with, on what its client calls `input`'s run."""
        self.ctx.services[ASKED_AS] = input.run_id
        self.graph = cast(Any, SchemaFree(graph))
        self.subgraphs = LangGraphAgent(name=self.name, graph=self.graph).subgraphs

    def leaving(self) -> list[Letter]:
        """The run is ending: it takes no more messages; those of the person nobody read."""
        return self.ctx.mailbox.close() if self.ctx is not None else []

    async def hand_over(self) -> None:
        """Another server will go on with the run: what it holds is saved as it stands."""
        if self.ctx is not None and self.ctx.keeper is not None:
            await self.ctx.keeper.hand_over()

    async def prepare_stream(self, input: RunAgentInput, agent_state: Any, config: Any) -> Any:
        prepared = await super().prepare_stream(input, agent_state, config)
        if self._goes_on and prepared["stream"] is not None:
            prepared["stream"] = self.graph.astream_events(
                **self.get_stream_kwargs(input=None, config=prepared["config"], subgraphs=True, version="v2"))
        return prepared

    async def get_checkpoint_before_message(self, message_id: str, thread_id: str, config: Any = None) -> Any:
        """The state from which a changed question goes on. Where it is gone, the adapter would begin an empty chat."""
        found = await super().get_checkpoint_before_message(message_id, thread_id, config)
        now = await self.graph.aget_state({"configurable": {"thread_id": thread_id}})
        ids = [m.id for m in now.values.get("messages", []) if isinstance(m, HumanMessage)]
        there = {m.id for m in found.values.get("messages", [])}
        if message_id in ids and not there.issuperset(ids[:ids.index(message_id)]):
            raise TooLongAgoError("this question was asked too long ago to be changed",
                                  fix="ask it again as a new one; storage.keep_states says how many can be changed")
        return found

    def get_stream_kwargs(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        found: dict[str, Any] = super().get_stream_kwargs(*args, **kwargs)
        found["context"] = self.ctx
        found["durability"] = self.keystone.durability
        return found

    def get_state_snapshot(self, state: Any) -> Any:
        """What a client may see of a state. The adapter copies it after each step, so a chat's whole record would be
        copied each time to be left out later."""
        return _public(super().get_state_snapshot(state))

    def _filter_reserved_input_messages(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        now = datetime.now(UTC).isoformat()
        return [m.model_copy(update={"additional_kwargs": m.additional_kwargs | {AT: now}})
                for m in messages if isinstance(m, HumanMessage)]

    @staticmethod
    def _detect_edited_human_message(incoming_messages: list[BaseMessage], checkpoint_messages: list[BaseMessage]
                                     ) -> HumanMessage | None:
        """A question that is asked again with its id is answered anew, whether or not its words have changed: the
        adapter looks at the words only, and would go on behind the first answer."""
        changed = LangGraphAgent._detect_edited_human_message(incoming_messages, checkpoint_messages)
        newest = next((m for m in reversed(incoming_messages) if isinstance(m, HumanMessage)), None)
        there = {m.id for m in checkpoint_messages if isinstance(m, HumanMessage)}
        return changed or (newest if newest is not None and newest.id in there else None)

    def _keyed(self, input: RunAgentInput) -> RunAgentInput:
        """The input on the thread as it is stored, and the run's context."""
        thread = thread_key(self.principal, input.thread_id)
        self.ctx = self.keystone.context(self.principal, thread_id=thread,
                                         incognito=self.incognito or asks_incognito(input))
        if (alone := asked_alone(input.forwarded_props)) is not None:
            alone.apply(self.ctx)
        self.ctx.services.update(asked_aloud(input.forwarded_props))
        self.ctx.services[GO_AHEAD] = goes_ahead(input)
        if (depth := depth_asked(input)) in self.keystone.builder.depths:  # one kept for later may be gone by now
            self.ctx.services[DEPTH] = depth
        props = input.forwarded_props if isinstance(input.forwarded_props, dict) else {}
        self.ctx.services |= screen_of(props) | {MESSAGE: message_of(props)}
        self.ctx.services |= {name: props.get(name) for name in (HAND_ON_TO, HANDED_ON)}
        if asked_by_agent(input):
            self.ctx.services.setdefault("priority", "thread")
        elif self.ctx.service(SPOKEN):
            self.ctx.services.setdefault("priority", "talking")
        return input.model_copy(update={"thread_id": thread})

    async def run(self, input: RunAgentInput) -> AsyncGenerator[Any, None]:
        keyed = self._keyed(input)
        answers = resume_answers(keyed)
        if answers:
            self.ctx = await self.keystone.go_on(self.ctx, answers)
        else:
            await self._nothing_waits(keyed.thread_id)
            await self.keystone.begin(self.ctx, self.name)
        self._use(self.keystone.graph(self.ctx, self.name), input)
        async for event in self._events(keyed, input.thread_id):
            yield event

    async def _nothing_waits(self, thread: str) -> None:
        """A new question instead of an answer: what the chat waited for is not done. Left waiting, the adapter would
        ask it again and lose the question."""
        graph = await self.keystone.graph_of(thread, self.name)
        if (await graph.aget_state({"configurable": {"thread_id": thread}})).interrupts:
            await stop_waiting(self.keystone, self.name, thread)

    async def carry_on(self, input: RunAgentInput, before: Sequence[BaseEvent]) -> AsyncGenerator[Any, None]:
        """Go on with the run of `input` after the events it has sent. What had finished is not done again."""
        for event in open_parts(before):
            yield event
        if before:
            yield as_custom(Event(type="run.carried_on", agent=self.name, data={"run_id": input.run_id}))
        keyed, answers = self._keyed(input), resume_answers(input)
        self._use(await self.keystone.graph_of(keyed.thread_id, self.name), input)
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": keyed.thread_id}})
        held = {m.id for m in (snapshot.values or {}).get("messages", [])}
        question = input.messages[-1].id if input.messages else None
        if not answers and question not in held:
            await self.keystone.begin(self.ctx, self.name)
            self._use(self.keystone.graph(self.ctx, self.name), input)
        else:
            await self.keystone.take_up(self.ctx)
            if answers and waits_for(keyed, snapshot):
                self.ctx.services.setdefault("settled", []).extend(a for a in answers if isinstance(a, str))
            else:
                keyed = keyed.model_copy(update={"messages": [], "resume": None, "forwarded_props": {}})
                self._goes_on = bool(snapshot.next)
                if not snapshot.next:
                    async for event in self._answer(keyed):
                        yield event
                    yield RunFinishedEvent(type=EventType.RUN_FINISHED, thread_id=input.thread_id, run_id=input.run_id)
                    return
        started = any(event.type == EventType.RUN_STARTED for event in before)
        async for event in self._events(keyed, input.thread_id):
            if not (started and event.type == EventType.RUN_STARTED):
                yield event

    async def _events(self, input: RunAgentInput, public_thread: str) -> AsyncGenerator[Any, None]:
        async for kind, item in self._merged(input):
            if kind == "error":
                yield run_failed(item)
                return
            if kind == "keystone":
                yield as_custom(item)
                continue
            if item.type == EventType.RUN_FINISHED:
                async for event in self._answer(input):
                    yield event
            translated = self._translate(item)
            if translated is not None:
                yield _public_thread(translated, public_thread)

    async def _handle_stream_events(self, input: RunAgentInput) -> AsyncGenerator[Any, None]:
        """The adapter's own, keeping what went wrong: it would send the client the error's raw text."""
        try:
            async for event in super()._handle_stream_events(input):
                yield event
        except Exception as exc:
            self._failure = exc
            raise

    async def _handle_single_event(self, event: Any, state: Any) -> AsyncGenerator[Any, None]:
        self._slot = (event.get("metadata") or {}).get("langgraph_checkpoint_ns") or None
        for part in _parts(event):
            if _pauses(part):
                continue
            async for sent in super()._handle_single_event(part, state):
                yield sent

    # The adapter has one place for the message being streamed. Members at work at once each need their own, or they
    # write the arguments of their calls into each other.

    def get_message_in_progress(self, run_id: str, lane: str | None = None) -> Any:
        return super().get_message_in_progress(run_id, lane or self._slot)

    def set_message_in_progress(self, run_id: str, data: Any, lane: str | None = None) -> None:
        super().set_message_in_progress(run_id, data, lane or self._slot)

    def clear_message_in_progress(self, run_id: str, lane: str | None = None) -> None:
        super().clear_message_in_progress(run_id, lane or self._slot)

    def _build_command_from_agui_resume(self, entries: list[Any], *, open_interrupts: Any = None) -> Command[Any]:
        """Each answer goes to the question it is for. Those nobody answered yet are asked again; one that was closed
        without an answer is a no."""
        asked = {i.id: i.metadata["langgraph"]["raw"] for i in open_interrupts or []}
        return Command(resume={entry.interrupt_id: _no_to(asked.get(entry.interrupt_id))
                               if entry.status == "cancelled" and entry.payload is None else entry.payload
                               for entry in entries})

    async def _merged(self, input: RunAgentInput) -> AsyncGenerator[tuple[str, Any], None]:
        """The adapter's events and this run's keystone events, in the order they happen."""
        self.ctx.services |= {GOES_ON_ELSEWHERE: self.gone, STILL_OURS: self.ours}
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        run_id = self.ctx.run_id

        def on_event(event: Event) -> None:
            if event.run_id == run_id:
                loop.call_soon_threadsafe(queue.put_nowait, ("keystone", event))

        async def pump() -> None:
            try:
                async with self.keystone.running(self.ctx):
                    async for item in LangGraphAgent.run(self, input):
                        if item.type == EventType.RUN_ERROR:
                            raise self._failure or RuntimeError(item.message)
                        await queue.put(("agui", item))
            except Exception as exc:
                await queue.put(("error", exc))
            finally:
                await queue.put(("end", None))

        unsubscribe = subscribe(on_event)
        task = asyncio.create_task(pump())
        try:
            while (got := await queue.get())[0] != "end":
                yield got
        finally:
            unsubscribe()
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    def _translate(self, event: BaseEvent) -> BaseEvent | None:
        if event.type in DRAFT_TEXT:
            return None
        if event.type in STEPS and "." in str(getattr(event, "step_name", "")):
            return None
        if isinstance(event, StateSnapshotEvent):
            if event.snapshot == self._last_state:
                return None
            self._last_state = event.snapshot
            return event
        if isinstance(event, StateDeltaEvent):
            ops = [op for op in event.delta if not _op_path(op).lstrip("/").startswith(INTERNAL)]
            return event.model_copy(update={"delta": ops}) if ops else None
        return event

    async def _answer(self, input: RunAgentInput) -> AsyncGenerator[BaseEvent, None]:
        """The checked answer as one assistant message, `keystone.answer`, and the chat as the person sees it."""
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": input.thread_id}})
        values = dict(getattr(snapshot, "values", None) or {})
        await self.keystone.end(self.ctx, waits=bool(getattr(snapshot, "interrupts", None)), state=values)
        final = values.get(FINAL) or {}
        text = final.get("text")
        if text:
            message_id = answer_id(input.run_id)
            yield TextMessageStartEvent(type=EventType.TEXT_MESSAGE_START, message_id=message_id, role="assistant")
            yield TextMessageContentEvent(type=EventType.TEXT_MESSAGE_CONTENT, message_id=message_id, delta=text)
            yield TextMessageEndEvent(type=EventType.TEXT_MESSAGE_END, message_id=message_id)
            held = {k: final.get(k) for k in ("kind", "text", "flags", "doubts", "data", "data_as_of")}
            yield as_custom(Event(type="answer", agent=self.name, run_id=self.ctx.run_id,
                                  data=held | {
                                      "figures": cited(final, self.ctx.results),
                                      "spent": self.keystone.spending.facts(self.ctx)}))
        yield MessagesSnapshotEvent(type=EventType.MESSAGES_SNAPSHOT, messages=chat_messages(values))
