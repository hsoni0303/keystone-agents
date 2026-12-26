"""Asking: a question put to an agent, waited for or streamed, answered when it waits for the person, finished after its
process died, and reached while it works."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import HumanMessage
from langgraph.types import Command, Durability

from keystone.agents.answer_now import ask_answer_now
from keystone.agents.build import Builder
from keystone.agents.editions import REPLACED, TEAM, works_with
from keystone.agents.keeping import Runs
from keystone.agents.members import stop_call
from keystone.agents.plans import stop_plans
from keystone.agents.reply import Reply
from keystone.agents.requests import Requests
from keystone.agents.slow import slow_work
from keystone.agents.spending import Spending
from keystone.agents.steering import steer as send_steer
from keystone.core.depth import DEPTH, depth_named
from keystone.core.errors import ConfigError, NotFoundError, SeveralQuestionsError
from keystone.core.events import STREAM_KEY, Event
from keystone.core.features import Features
from keystone.core.principal import Principal
from keystone.core.run import RunContext
from keystone.core.state import ENTRY, FINAL, GOES_ON_ELSEWHERE, MOST_STEPS, SETTLED
from keystone.documents import Attachments
from keystone.mcp.sessions import sessions_for
from keystone.memory import Memory
from keystone.storage import Storage


@dataclass(frozen=True)
class Ending:
    """How a run stopped working here."""

    how: Literal["finished", "waiting", "failed", "cancelled", "handed_over"]
    """`waiting`: for the person; `handed_over`: another server goes on with it."""
    state: Mapping[str, Any] = field(default_factory=dict)
    """Its graph's, once it came to its end."""
    error: BaseException | None = None


OnEnd = Callable[[RunContext, Ending], Awaitable[None]]


class Asking:
    """The half of `Keystone` that runs questions. The other half builds the agents and what they share."""

    features: Features
    attachments: Attachments
    storage: Storage | None
    builder: Builder
    runs: Runs
    requests: Requests
    memory: Memory
    spending: Spending
    on_run: list[Callable[[RunContext], Awaitable[None]]]
    """Each told of a question that comes or goes on, before the agent works: what it should find in the context."""
    on_end: list[OnEnd]
    """Each told once a run stopped working, before the person has its answer."""
    depth_of: Callable[[RunContext], Awaitable[str | None]] | None = None
    """How deep a chat works where the question does not say."""
    _live: dict[str, RunContext]

    def reads_files(self, name: str | None = None) -> bool:
        raise NotImplementedError

    def compile(self, name: str | None = None, *, team: Builder | None = None) -> Any:
        raise NotImplementedError

    def context(self, user: str | Principal | None = None, *, thread_id: str | None = None, incognito: bool = False
                ) -> RunContext:
        raise NotImplementedError

    async def prepare(self) -> None:
        raise NotImplementedError

    async def list_tools(self, team: Builder) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError

    def _default_agent(self) -> str:
        raise NotImplementedError

    @property
    def durability(self) -> Durability:
        """When LangGraph writes a step down. With a database, before the next one starts: written beside it, a step
        that had ended could be lost with the process, and its work done again."""
        return "async" if self.storage is None else "sync"

    @staticmethod
    def _config(ctx: RunContext) -> dict[str, Any]:
        if ctx.thread_id is None:
            ctx.thread_id = ctx.run_id
        return {"configurable": {"thread_id": ctx.thread_id}, "recursion_limit": MOST_STEPS}

    async def begin(self, ctx: RunContext, agent: str | None = None) -> None:
        """A new question to `agent` on `ctx`'s chat (`ask` calls it; so does whoever runs a graph itself). It works
        with the agents as they are now, whatever becomes of them meanwhile."""
        await self.prepare()
        ctx.services[ENTRY] = agent or self._default_agent()
        if ctx.service(DEPTH) is None and self.depth_of is not None:
            ctx.services[DEPTH] = await self.depth_of(ctx)
        ctx.services[DEPTH] = depth_named(self.builder.depths, ctx.service(DEPTH))
        works_with(ctx, self.builder.at(ctx.service(DEPTH)))
        await self.runs.begin(ctx, agent)
        await asyncio.gather(self.requests.note_chat(ctx), self.memory.note(ctx))
        await self._noted(ctx)

    async def go_on(self, ctx: RunContext, answers: Iterable[Any]) -> RunContext:
        """The context that the run waiting on `ctx`'s chat goes on with, now that the person gave these answers."""
        await self._team_of(ctx.thread_id or "")
        ctx = await self.runs.take(ctx)
        await self.memory.note(ctx)
        await self._noted(ctx)
        ctx.services.setdefault(SETTLED, []).extend(a for a in answers if isinstance(a, str))
        return ctx

    async def take_up(self, ctx: RunContext) -> None:
        """The run of `ctx`'s chat goes on after its process ended."""
        await self.runs.carry_on(ctx)
        await self.memory.note(ctx)
        await self._noted(ctx)

    async def _noted(self, ctx: RunContext) -> None:
        for note in self.on_run:
            await note(ctx)

    def graph(self, ctx: RunContext, agent: str | None = None) -> Any:
        """The agent's graph, in the version `ctx`'s run began with."""
        return self.compile(agent or ctx.service(ENTRY), team=ctx.service(TEAM))

    async def graph_of(self, thread_id: str, agent: str | None = None) -> Any:
        """The agent's graph, in the version the chat's last run began with: what waits there is found with it only.
        Without `agent`, the one that was asked."""
        team = await self._team_of(thread_id)
        return self.compile(agent or await self.runs.entry(thread_id), team=team)

    async def _team_of(self, thread_id: str) -> Builder:
        """The agents the chat's last run works with, ready to be made."""
        await self.prepare()
        team = await self.runs.team(thread_id) or self.builder
        await self.list_tools(team)
        return team

    async def end(self, ctx: RunContext, *, waits: bool, state: Mapping[str, Any] | None = None) -> None:
        """The run stopped working: it ended, or it waits for the person. `state`: its graph's."""
        await self._stopped(ctx, Ending("waiting" if waits else "finished", state or {}))
        if waits:
            await self.runs.pause(ctx)
            return
        if ctx.keeper is not None:
            await ctx.keeper.save()
        if self.storage is not None:
            await self.storage.ended(ctx.thread_id or "")
        self.memory.answered(ctx)

    async def _stopped(self, ctx: RunContext, ending: Ending) -> None:
        for tell in self.on_end:
            await tell(ctx, ending)

    async def _reply(self, state: dict[str, Any], ctx: RunContext) -> Reply:
        waiting = {i.id: i.value for i in state.get("__interrupt__", [])}
        final = state.get(FINAL)
        text = (final or {}).get("text") or ""
        await self.end(ctx, waits=bool(waiting), state=state)
        return Reply(text=text, thread_id=ctx.thread_id or "", run_id=ctx.run_id, final=final, interrupts=waiting,
                     unread=[letter.text for letter in ctx.mailbox.close()], spent=self.spending.facts(ctx))

    async def ask(self, question: str, *, agent: str | None = None, user: str | Principal | None = None,
                  thread_id: str | None = None, context: RunContext | None = None,
                  files: Sequence[str | Path] = (), incognito: bool = False, depth: str | None = None) -> Reply:
        """Ask a question and wait for the checked answer (or the question the run is waiting on). `files` are
        attached to the chat first. `incognito`: nothing remembered is read, and nothing of the chat is remembered.
        `depth`: a step of the project's `depth:`."""
        if files and not self.reads_files(agent):
            raise ConfigError(f"{agent or self._default_agent()} can't read attached files",
                              fix="give it, or a member of its team, the tool read_attachment")
        ctx = context or self.context(user, thread_id=thread_id, incognito=incognito)
        ctx.services |= {DEPTH: depth} if depth is not None else {}
        config = self._config(ctx)
        for path in files:
            await self.attachments.add(ctx.thread_id or "", Path(path).name, await asyncio.to_thread(
                Path(path).read_bytes))
        await self.begin(ctx, agent or self._default_agent())
        async with self.running(ctx):
            state = await self.graph(ctx, agent).ainvoke({"messages": [HumanMessage(question)]}, config=config,
                                                         context=ctx, durability=self.durability)
        return await self._reply(state, ctx)

    def ask_sync(self, question: str, **options: Any) -> Reply:
        async def once() -> Reply:
            try:
                return await self.ask(question, **options)
            finally:
                await self.close()

        return asyncio.run(once())

    async def resume(self, answer: Any, *, thread_id: str, agent: str | None = None,
                     user: str | Principal | None = None) -> Reply:
        """Continue a run that waits on the person (a question or an approval) with their answer, or with
        `{interrupt id: answer}` when it waits on several."""
        ctx = self.context(user, thread_id=thread_id)
        waiting = (await (await self.graph_of(thread_id, agent)).aget_state(self._config(ctx))).interrupts
        by_id = isinstance(answer, Mapping) and answer and answer.keys() <= {i.id for i in waiting}
        if len(waiting) > 1 and not by_id:
            raise SeveralQuestionsError(f"the run waits on {len(waiting)} answers, and this is one",
                                        fix="give each by its id, {id: answer}: they are the keys of the reply's "
                                            "`interrupts`")
        ctx = await self.go_on(ctx, answer.values() if isinstance(answer, Mapping) else [answer])
        async with self.running(ctx):
            state = await self.graph(ctx, agent).ainvoke(Command(resume=answer), config=self._config(ctx),
                                                         context=ctx, durability=self.durability)
        return await self._reply(state, ctx)

    async def carry_on(self, *, thread_id: str, agent: str | None = None, user: str | Principal | None = None) -> Reply:
        """Finish a run whose process ended while it worked (with `storage:`). What had finished is not done again."""
        ctx = self.context(user, thread_id=thread_id)
        graph, config = await self.graph_of(thread_id, agent), self._config(ctx)
        if not (await graph.aget_state(config)).next:
            raise NotFoundError("no run was cut short on this chat")
        await self.take_up(ctx)
        async with self.running(ctx):
            state = await graph.ainvoke(None, config=config, context=ctx, durability=self.durability)
        return await self._reply(state, ctx)

    async def stream(self, question: str, *, agent: str | None = None, user: str | Principal | None = None,
                     thread_id: str | None = None, context: RunContext | None = None) -> AsyncIterator[Event]:
        """The run's keystone events as they happen, ending with `answer.accepted` (or a waiting question)."""
        ctx = context or self.context(user, thread_id=thread_id)
        config = self._config(ctx)
        await self.begin(ctx, agent or self._default_agent())
        graph = self.graph(ctx, agent)
        async with self.running(ctx):
            async for _, mode, chunk in graph.astream(
                    {"messages": [HumanMessage(question)]}, config=config, context=ctx, stream_mode=["custom"],
                    subgraphs=True, durability=self.durability):
                if mode == "custom" and isinstance(chunk, dict) and STREAM_KEY in chunk:
                    yield Event.model_validate(chunk[STREAM_KEY])
        ended = await graph.aget_state(config)
        await self.end(ctx, waits=bool(ended.interrupts), state=ended.values)

    @asynccontextmanager
    async def running(self, ctx: RunContext) -> AsyncIterator[None]:
        """A run is live on its thread meanwhile, so `steer` reaches it (servers wrap the runs they start in this). One
        that fails or is given up leaves nothing working behind it; one that waits for the person goes on later."""
        thread = ctx.thread_id or ""
        ctx.mailbox.open()
        self._live[thread] = ctx
        try:
            if replaced := ctx.services.pop(REPLACED, None):
                ctx.emit("agent.replaced", agents=replaced)
            with sessions_for(ctx):
                yield
        except BaseException as exc:
            stop_plans(ctx)
            await self._stopped(ctx, _ending(ctx, exc))
            raise
        finally:
            await slow_work(ctx).end()
            if self.storage is not None:
                await self.storage.settle(thread)
            if self._live.get(thread) is ctx:
                del self._live[thread]

    def steer(self, thread_id: str, text: str, call_id: str | None = None, *, by_agent: bool = False) -> bool:
        """Send a message to a running question (its top agent, or one running member call). False when nothing runs
        there, or the run is ending and nobody would read it. `by_agent`: an agent passes it on, so that no standing
        yes counts for what the run does from then on."""
        ctx = self._live.get(thread_id)
        if ctx is None or not self.features.steering:
            return False
        return send_steer(ctx, text, call_id, by_agent=by_agent) is not None

    def stop_call(self, thread_id: str, call_id: str) -> bool:
        """Stop one member's work in a running question; the rest goes on. False when it isn't at work there."""
        ctx = self._live.get(thread_id)
        return ctx is not None and stop_call(ctx, call_id)

    def answer_now(self, thread_id: str) -> bool:
        """Have a running question stop its work and answer with what it holds. False when nothing runs there."""
        ctx = self._live.get(thread_id)
        if ctx is None or not self.features.steering:
            return False
        ask_answer_now(ctx)
        return True


def _ending(ctx: RunContext, exc: BaseException) -> Ending:
    if isinstance(exc, Exception):
        return Ending("failed", error=exc)
    return Ending("handed_over" if ctx.service(GOES_ON_ELSEWHERE, bool)() else "cancelled")
