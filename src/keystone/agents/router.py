"""The fast path: before an orchestrator's first model call on a question, a small model may route a question one
member clearly answers straight to it. The route is an ordinary `delegate` call placed in the history, so the
orchestrator still writes (and the checks still check) the answer; anything unclear goes the normal way."""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from keystone.core.run import current
from keystone.core.specs import OrchestratorSpec
from keystone.core.state import asks
from keystone.core.tokens import THINK
from keystone.models import ModelCalls, ModelFailedError

log = logging.getLogger("keystone.agents")

ROUTE = """Pick who should answer the question below.

{members}

If exactly one of them clearly answers the whole question on its own, reply with just its name. If the question
needs more than one, is unclear, refers back to earlier messages, or is small talk, reply with: none"""


def route(reply: str, members: list[str]) -> str | None:
    """The member a router reply names, or None."""
    text = THINK.sub("", reply).strip().lower()
    words = set(re.findall(r"[\w-]+", text))
    named = [m for m in members if m.lower() in words]
    return named[0] if len(named) == 1 and "none" not in words else None


class Router(AgentMiddleware):
    def __init__(self, spec: OrchestratorSpec, model: BaseChatModel, describe: dict[str, str],
                 calls: ModelCalls | None = None) -> None:
        super().__init__()
        self.spec = spec
        self.model = model
        self.describe = describe
        self.calls = calls or ModelCalls()

    @staticmethod
    def _fresh_question(state: Any) -> str | None:
        """The question when this is the first model call of a turn; the earlier question goes along as context."""
        messages = state["messages"]
        if not messages or not asks(messages[-1]):
            return None
        earlier = [m for m in messages[:-1] if asks(m)]
        question = str(messages[-1].text)
        return f"(Earlier question: {earlier[-1].text})\n{question}" if earlier else question

    def _prompt(self, question: str) -> list[Any]:
        members = "\n".join(f"- {name}: {text}" for name, text in self.describe.items())
        return [SystemMessage(ROUTE.format(members=members)), HumanMessage(question)]

    def _jump(self, member: str, state: Any) -> dict[str, Any]:
        need = str(state["messages"][-1].text)
        call = {"name": "delegate", "args": {"member": member, "need": need}, "id": f"route-{uuid.uuid4().hex[:8]}",
                "type": "tool_call"}
        return {"messages": [AIMessage("", tool_calls=[call])], "jump_to": "tools"}

    @hook_config(can_jump_to=["tools"])
    async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        question = self._fresh_question(state)
        if question is None:
            return None
        try:
            reply = await self.calls.ask(lambda: self.model.ainvoke(self._prompt(question)), current(runtime))
        except ModelFailedError as exc:  # only the short cut is lost: the question goes the normal way
            log.warning("the router's model failed: %s", exc)
            return None
        member = route(str(reply.text), list(self.describe))
        if member is None:
            return None
        current(runtime).emit("route.chosen", member=member)
        return self._jump(member, state)
