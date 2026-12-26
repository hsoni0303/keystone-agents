"""Members that work beside each other, across a crash."""

import asyncio
import re
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.runtime import Runtime

from keystone.agents.frame import SHARED
from keystone.agents.keeping import notes_of, restore
from keystone.agents.phases import Phases
from keystone.agents.workflow import Work
from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.core.specs import Orchestrator, Worker
from keystone.core.state import FINAL

READER = Worker(name="reader", description="reads")
LEAD = Orchestrator(name="lead", members=["reader"], max_parallel=2)
ASKED = Phases.model_validate({"title": "x", "phases": [
    {"id": "read", "member": "reader", "each": "{p1.rows}", "need": "Open letter {item.letter}.",
     "gives": [{"name": "about", "what": "topic"}]}]})


class MemberState(TypedDict, total=False):
    messages: list[Any]
    keystone_final: Any


class ToolState(TypedDict, total=False):
    out: str


class Team:
    def __init__(self, work: Any) -> None:
        self.graph = StateGraph(MemberState, context_schema=RunContext).add_node("n", work).add_edge(START, "n") \
            .compile()

    def spec(self, name: str) -> Any:
        return READER

    def compiled(self, spec: Any) -> Any:
        return self.graph

    build = compiled


def fresh() -> RunContext:
    ctx = RunContext(thread_id="t")
    for key, kind in SHARED.items():
        ctx.services.setdefault(key, kind())
    ctx.services["spec"] = LEAD
    return ctx


async def test_pieces_begun_again_after_a_crash_get_their_own_results() -> None:
    first_two, crashed = asyncio.Event(), False

    async def member(state: MemberState) -> dict[str, Any]:
        found = re.search(r"letter (\d+)", state["messages"][-1].text)
        assert found is not None
        if int(found[1]) > 2 and not crashed:
            first_two.set()
            await asyncio.sleep(60)
        return {FINAL: {"kind": "report", "object": {"about": f"topic {found[1]}"}, "flags": [], "figures": {}}}

    team = Team(member)

    async def tools(state: ToolState, runtime: Runtime[RunContext]) -> ToolState:
        return {"out": (await Work(runtime.context, team, LEAD, ASKED, 100).run())[0]}

    graph = StateGraph(ToolState, context_schema=RunContext).add_node("tools", tools).add_edge(START, "tools") \
        .compile(checkpointer=InMemorySaver())
    config, before = {"configurable": {"thread_id": "t"}}, fresh()
    hold(before, {"rows": [{"letter": str(n)} for n in range(1, 5)]})
    dying = asyncio.create_task(graph.ainvoke({"out": ""}, config, context=before, durability="sync"))
    waiting = asyncio.create_task(first_two.wait())
    await asyncio.wait({dying, waiting}, return_when=asyncio.FIRST_COMPLETED)
    assert waiting.done(), dying.exception()
    await asyncio.sleep(0.2)
    kept, notes, crashed = before.store.dump(), notes_of(before), True  # the process is gone; its checkpoints stay

    after = fresh()
    after.store.load(kept)
    restore(after, notes)
    await graph.ainvoke(None, config, context=after, durability="sync")
    rows = after.results.all("phase")[-1].value["rows"]
    assert [r["about"] for r in rows] == [f"topic {n}" for n in range(1, 5)]
    dying.cancel()
    await asyncio.wait({dying})
