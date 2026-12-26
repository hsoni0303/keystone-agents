"""Counting a prompt: skip when a cheap pre-filter shows it is far under, use the model server's tokenizer when it has
one (vLLM's `/tokenize`, chat template and tools included), else a measured character ratio."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

import httpx
from langchain_core.messages import BaseMessage, convert_to_openai_messages
from langchain_core.utils.function_calling import convert_to_openai_tool

from keystone.core.http import bearer
from keystone.core.tokens import CHARS_PER_TOKEN, message_chars, reasoning_of

log = logging.getLogger("keystone.context")
MESSAGE_CHARS = 16
"""What a message takes besides its text: who says it, and the marks around it."""


@runtime_checkable
class PromptCounter(Protocol):
    async def count(self, messages: Sequence[BaseMessage], tools: Sequence[Any] = ()) -> int: ...


def prompt_chars(messages: Sequence[BaseMessage], tools: Sequence[Any] = ()) -> int:
    tool_chars = sum(len(json.dumps(_tool_json(t), default=str)) for t in tools)
    return sum(message_chars(m) + MESSAGE_CHARS for m in messages) + tool_chars


def _tool_json(tool: Any) -> Any:
    try:
        return convert_to_openai_tool(tool)
    except (ValueError, TypeError, AttributeError, LookupError):
        return str(tool)


def _openai_messages(messages: Sequence[BaseMessage]) -> list[dict[str, Any]]:
    """The messages as the server gets them, reasoning included."""
    out = []
    for message in messages:
        sent = dict(convert_to_openai_messages(message))
        if text := reasoning_of(message):
            sent["reasoning"] = text
        out.append(sent)
    return out


class ApproxCounter:
    def __init__(self, chars_per_token: float = CHARS_PER_TOKEN) -> None:
        self.chars_per_token = chars_per_token

    async def count(self, messages: Sequence[BaseMessage], tools: Sequence[Any] = ()) -> int:
        return int(prompt_chars(messages, tools) / self.chars_per_token) + 1


class ServerCounter:
    """vLLM's tokenizer endpoint (`POST {server}/tokenize`). Falls back to the ratio when the server can't count,
    and asks again after `retry_s`."""

    def __init__(self, base_url: str, model: str, *, api_key: str | None = None, timeout: float = 15.0,
                 retry_s: float = 300.0, fallback: ApproxCounter | None = None) -> None:
        root = base_url.rstrip("/")
        self.url = root.removesuffix("/v1") + "/tokenize"
        self.model = model
        self.headers = bearer(api_key)
        self.timeout = timeout
        self.retry_s = retry_s
        self.fallback = fallback or ApproxCounter()
        self._down_until = 0.0

    async def count(self, messages: Sequence[BaseMessage], tools: Sequence[Any] = ()) -> int:
        if time.monotonic() < self._down_until:
            return await self.fallback.count(messages, tools)
        body: dict[str, Any] = {"model": self.model, "messages": _openai_messages(messages)}
        if tools:
            body["tools"] = [_tool_json(t) for t in tools]
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=self.headers) as client:
                response = await client.post(self.url, json=body)
                response.raise_for_status()
                return int(response.json()["count"])
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            log.info("token counting endpoint unavailable at %s; using the character ratio", self.url)
            self._down_until = time.monotonic() + self.retry_s
            return await self.fallback.count(messages, tools)


class PrefilteredCounter:
    """Counts exactly only when the prompt might be over `threshold`: chars / `prefilter_ratio` under it means under."""

    def __init__(self, inner: PromptCounter, prefilter_ratio: float = 2.0) -> None:
        self.inner = inner
        self.prefilter_ratio = prefilter_ratio

    async def count_if_near(self, messages: Sequence[BaseMessage], tools: Sequence[Any], threshold: int) -> int | None:
        if prompt_chars(messages, tools) / self.prefilter_ratio < threshold:
            return None
        return await self.inner.count(messages, tools)
