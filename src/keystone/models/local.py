"""The local-model adapter: what open models served by vLLM, llama.cpp or Ollama need to call tools reliably.

- Tool-argument repair: arguments that are almost JSON (code fences, single quotes, trailing commas, Python literals)
  are repaired; lists and objects that came as text are read as what the tool declares (`arguments.py`); tool calls a
  model wrote as text (`<tool_call>{...}</tool_call>`) are lifted into real calls.
- Reasoning: `<think>…</think>` text is moved out of the answer into `additional_kwargs`, kept or dropped
  as configured.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, BaseMessage

from keystone.core.hashing import new_id
from keystone.core.tokens import REASONING, THINK
from keystone.models.arguments import decode, repair_json, schemas

TEXT_TOOL_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)


def _repair_invalid(message: AIMessage, known: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    fixed, still = [], []
    for call in message.invalid_tool_calls or []:
        name = call.get("name")
        try:
            args = repair_json(call.get("args") or "{}")
        except ValueError:
            still.append(dict(call))
            continue
        if name in known and isinstance(args, dict):
            fixed.append({"name": name, "args": args, "id": call.get("id") or f"call_{new_id()}",
                          "type": "tool_call"})
        else:
            still.append(dict(call))
    return fixed, still


def _lift_text_calls(content: str, known: set[str]) -> tuple[str, list[dict[str, Any]]]:
    calls = []
    for match in TEXT_TOOL_CALL.finditer(content):
        try:
            data = repair_json(match.group(1))
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("name") in known:
            args = data.get("arguments") or data.get("args") or {}
            if isinstance(args, str):
                try:
                    args = repair_json(args)
                except ValueError:
                    continue
            calls.append({"name": data["name"], "args": args, "id": f"call_{new_id()}",
                          "type": "tool_call"})
    return (TEXT_TOOL_CALL.sub("", content).strip() if calls else content), calls


def adapt(message: AIMessage, tools: Mapping[str, dict[str, Any]], *, repair: bool = True, keep_reasoning: bool = True
          ) -> AIMessage:
    """A model reply with reasoning moved aside and tool calls repaired. `tools`: each tool offered and its
    parameters."""
    tool_names = set(tools)
    content = message.content if isinstance(message.content, str) else None
    updates: dict[str, Any] = {}
    extra = dict(message.additional_kwargs)
    if content is not None and (thoughts := THINK.findall(content)):
        content = THINK.sub("", content).strip()
        if keep_reasoning:
            extra[REASONING] = "\n".join(t.strip() for t in thoughts)
        updates["content"] = content
    if repair:
        fixed, still = _repair_invalid(message, tool_names)
        calls: list[dict[str, Any]] = [*map(dict, message.tool_calls), *fixed]
        if content is not None and not calls:
            content, lifted = _lift_text_calls(content, tool_names)
            if lifted:
                calls, updates["content"] = lifted, content
        calls = [{**c, "args": decode(c["args"], tools.get(c["name"], {}))} for c in calls]
        if calls != message.tool_calls:
            updates["tool_calls"] = calls
            updates["invalid_tool_calls"] = still
    if extra != message.additional_kwargs:
        updates["additional_kwargs"] = extra
    return message.model_copy(update=updates) if updates else message


class LocalModelMiddleware(AgentMiddleware):
    """Applies `adapt` to every model reply."""

    def __init__(self, *, repair: bool = True, keep_reasoning: bool = True) -> None:
        super().__init__()
        self.repair = repair
        self.keep_reasoning = keep_reasoning

    def _adapt(self, request: ModelRequest, response: ModelResponse) -> ModelResponse:
        known = schemas(request.tools)
        result: list[BaseMessage] = [
            adapt(m, known, repair=self.repair, keep_reasoning=self.keep_reasoning) if isinstance(m, AIMessage) else m
            for m in response.result
        ]
        return ModelResponse(result=result, structured_response=response.structured_response)

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        return self._adapt(request, handler(request))

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        return self._adapt(request, await handler(request))
