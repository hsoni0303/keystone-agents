"""What waits for the person's word."""

from typing import Any

import pytest
from langchain.agents import create_agent
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from keystone.agents import Keystone
from keystone.agents.approvals import approval_middleware
from keystone.agents.rules import THEIR_RULES
from keystone.core.ruling import Rule
from keystone.core.run import RunContext
from keystone.core.specs import WorkerSpec
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call


@pytest.fixture
def sent() -> list[str]:
    return []


@pytest.fixture
def send(sent: list[str]) -> BaseTool:
    @tool
    def send_letter(to: str) -> str:
        """Send a letter."""
        sent.append(to)
        return "sent"

    return with_meta(send_letter, risk="write", kind="action")


def waiting_agent(send: BaseTool) -> Any:
    spec = WorkerSpec.model_validate({"name": "desk", "kind": "worker", "description": "d"})
    return create_agent(ScriptedChatModel(script=[call("send_letter", to="Ann"), "Finished."]), [send],
                        middleware=approval_middleware(spec, [send], rules=True), context_schema=RunContext,
                        checkpointer=InMemorySaver())


@pytest.mark.parametrize(("decision", "done"), [
    ({"type": "reject", "message": "no"}, []), ({"type": "approve"}, ["Ann"]),
])
async def test_a_rule_made_meanwhile_changes_no_question(send: BaseTool, sent: list[str], decision: dict[str, Any],
                                                         done: list[str]) -> None:
    agent, ctx, config = waiting_agent(send), RunContext(), {"configurable": {"thread_id": "t"}}
    state = await agent.ainvoke({"messages": [("user", "write to Ann")]}, config, context=ctx)
    assert state["__interrupt__"]
    assert sent == []
    ctx.services[THEIR_RULES] = [Rule(id="r", owner="me", tool="send_letter", may="allow")]
    await agent.ainvoke(Command(resume={"decisions": [decision]}), config, context=ctx)
    assert sent == done


async def test_an_allowed_tool_does_not_ask(send: BaseTool, sent: list[str]) -> None:
    ctx = RunContext()
    ctx.services[THEIR_RULES] = [Rule(id="r", owner="me", tool="send_letter", may="allow")]
    state = await waiting_agent(send).ainvoke({"messages": [("user", "write to Ann")]},
                                              {"configurable": {"thread_id": "t"}}, context=ctx)
    assert "__interrupt__" not in state
    assert sent == ["Ann"]


class Models:
    """One scripted model for every agent."""

    def __init__(self, *script: Any) -> None:
        self.model = ScriptedChatModel(script=list(script))

    def get(self, name: str | None = None, effort: Any = None) -> ScriptedChatModel:
        return self.model

    def names(self) -> list[str]:
        return ["scripted"]

    def context_tokens(self, name: str | None = None) -> int:
        return 32_000


@pytest.mark.parametrize(("decision", "done"), [
    ({"type": "reject", "message": "no"}, []), ({"type": "approve"}, ["Ann"]),
])
async def test_a_sub_agent_asks_too(send: BaseTool, sent: list[str], decision: dict[str, Any], done: list[str]
                                    ) -> None:
    spec = WorkerSpec.model_validate({
        "name": "desk", "kind": "worker", "description": "d", "tools": [send], "report": {"schema": "text"},
        "subagents": [{"name": "clerk", "description": "writes letters", "prompt": "Write."}]})
    models = Models(call("task", description="write to Ann", subagent_type="clerk"), call("send_letter", to="Ann"),
                    "The clerk is done.", "Finished.")
    keystone = Keystone([spec], models=models)
    reply = await keystone.ask("write to Ann", thread_id="t")
    assert "send_letter" in str(reply.waiting)
    assert sent == []
    await keystone.resume({"decisions": [decision]}, thread_id="t")
    assert sent == done
