"""A chat model that replies from a script, for tests and evals without a model server."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field, PrivateAttr

Step = AIMessage | str | Callable[[list[BaseMessage]], AIMessage | str]


def call(name: str, /, **args: Any) -> AIMessage:
    """A reply that calls one tool."""
    return calls((name, args))


def calls(*items: tuple[str, dict[str, Any]], text: str = "") -> AIMessage:
    """A reply that calls several tools at once."""
    return AIMessage(content=text, tool_calls=[
        {"name": n, "args": a, "id": f"call_{uuid.uuid4().hex[:10]}", "type": "tool_call"} for n, a in items])


class ScriptedChatModel(BaseChatModel):
    """Each model call takes the next step: a message, a text reply, or a function of the conversation so far."""

    script: list[Any] = Field(default_factory=list)
    seen: list[list[BaseMessage]] = Field(default_factory=list)
    _position: int = PrivateAttr(default=0)

    @property
    def _llm_type(self) -> str:
        return "keystone-scripted"

    @property
    def remaining(self) -> int:
        return len(self.script) - self._position

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedChatModel:
        return self

    def _next(self, messages: list[BaseMessage]) -> AIMessage:
        if self._position >= len(self.script):
            raise RuntimeError(f"the script has no step {self._position + 1} (it has {len(self.script)})")
        step = self.script[self._position]
        self._position += 1
        self.seen.append(list(messages))
        if callable(step):
            step = step(messages)
        return AIMessage(content=step) if isinstance(step, str) else step

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None,
                  run_manager: CallbackManagerForLLMRun | None = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._next(messages))])
