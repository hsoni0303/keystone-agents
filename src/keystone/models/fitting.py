"""What a model refuses in a request is left out, and it is asked once more. Two things that work with most models are
refused by some, and only the server knows by which:

- Claude seals each piece of its reasoning to all that stood before it. Once that changes (old results are cleared, a
  tool is held back), the newer models refuse the whole request. The reasoning made until then is left out from there
  on: the reply that went without it is marked, so the next calls know without being refused again.
- A tool that must be called (`tool_choice`), as on an agent's last call. It is then only asked for."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage

from keystone.core.tokens import has_reasoning, without_reasoning
from keystone.models.failures import is_choice_refused, is_reasoning_refused

log = logging.getLogger("keystone.models")
FROM_HERE = "keystone_reasoning_from_here"
"""In a reply's `response_metadata`: it was made without the reasoning of all before it."""


def _without(messages: list[AnyMessage], until: int) -> list[AnyMessage]:
    return [without_reasoning(m) if i < until and isinstance(m, AIMessage) and has_reasoning(m) else m
            for i, m in enumerate(messages)]


def _begun(request: ModelRequest) -> ModelRequest:
    """The request without the reasoning that an earlier call was refused for."""
    marked = [i for i, m in enumerate(request.messages)
              if isinstance(m, AIMessage) and m.response_metadata.get(FROM_HERE)]
    return request.override(messages=_without(request.messages, marked[-1])) if marked else request


def _less(request: ModelRequest, exc: Exception) -> ModelRequest | None:
    """The request without what it was refused for; None: that was something else, or it is out already."""
    if is_reasoning_refused(exc) and any(isinstance(m, AIMessage) and has_reasoning(m) for m in request.messages):
        log.info("the model takes its earlier reasoning no longer, since what stood before it has changed: left out")
        return request.override(messages=_without(request.messages, len(request.messages)))
    if is_choice_refused(exc) and request.tool_choice is not None:
        log.info("the model can't be made to call a tool: it is only asked to")
        return request.override(tool_choice=None)
    return None


def _marked(response: ModelResponse, asked: ModelRequest, sent: ModelRequest) -> ModelResponse:
    if sent.messages is not asked.messages:
        for message in response.result:
            message.response_metadata[FROM_HERE] = True
    return response


class FitRequest(AgentMiddleware):
    """Asks once more without what the model refused, for each thing it can go without."""

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> Any:
        asked = sent = _begun(request)
        while True:
            try:
                return _marked(handler(sent), asked, sent)
            except Exception as exc:
                less = _less(sent, exc)
                if less is None:
                    raise
            sent = less

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        asked = sent = _begun(request)
        while True:
            try:
                return _marked(await handler(sent), asked, sent)
            except Exception as exc:
                less = _less(sent, exc)
                if less is None:
                    raise
            sent = less
