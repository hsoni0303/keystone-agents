"""Any LangGraph graph as an agent people talk to or a member of a team: a Deep Agents agent, a `create_agent` of your
own, a graph from elsewhere. It works as it does by itself; its words are passed on, and named as unchecked."""

from __future__ import annotations

from typing import Any, NotRequired

from langchain.agents.middleware import AgentState
from langchain_core.messages import AIMessage, AnyMessage
from langgraph.graph import START, StateGraph

from keystone.core.plugins import import_object
from keystone.core.run import RunContext
from keystone.core.specs import GraphSpec
from keystone.core.state import FINAL

UNCHECKED = "from a graph of its own: its figures were not checked"


class GraphState(AgentState[Any]):
    keystone_final: NotRequired[dict[str, Any] | None]


def last_text(messages: list[Any]) -> str:
    return next((m.text for m in reversed(messages) if isinstance(m, AIMessage) and m.text.strip()), "")


def _graph(spec: GraphSpec) -> Any:
    target = import_object(spec.graph) if isinstance(spec.graph, str) else spec.graph
    return target if hasattr(target, "ainvoke") else target()


async def run_graph(spec: GraphSpec, messages: list[AnyMessage]) -> tuple[dict[str, Any], list[AnyMessage]]:
    """The graph's answer as a run's final record, and the messages it added."""
    key, out = spec.input.get("need", "messages"), spec.output.get("report", "messages")
    state = await _graph(spec).ainvoke({key: messages if key == "messages" else messages[-1].text})
    made = list(state.get("messages") or []) if key == out == "messages" else []
    text = last_text(made) if out == "messages" else str(state.get(out, ""))
    known = {m.id for m in messages}
    added = [m for m in made if m.id not in known] or [AIMessage(text)]
    return {"kind": "text", "object": {"findings": [text]}, "text": text, "figures": {}, "flags": [UNCHECKED]}, added


def compiled_graph(spec: GraphSpec, *, checkpointer: Any, store: Any) -> Any:
    """The graph as an agent of its own: with the chat kept, and its answer where every agent's is."""

    async def answer(state: GraphState) -> dict[str, Any]:
        final, added = await run_graph(spec, state["messages"])
        return {FINAL: final, "messages": added}

    graph = StateGraph(GraphState, context_schema=RunContext).add_node(spec.name, answer).add_edge(START, spec.name)
    return graph.compile(checkpointer=checkpointer, store=store, name=spec.name)
