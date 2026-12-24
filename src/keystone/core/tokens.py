"""How much a message takes of a prompt, and what of it is reasoning. A model's own counter is used when the caller has
one; otherwise a measured character ratio."""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AIMessage

CHARS_PER_TOKEN = 2.5
DEFAULT_CONTEXT_TOKENS = 32_768
"""A model's window when neither its settings nor its server say."""
THINK = re.compile(r"<think>(.*?)</think>", re.DOTALL)
"""Reasoning some open models write inline in their reply."""
REASONING = "reasoning_content"
"""Where a reply's reasoning is kept in `additional_kwargs` (LangChain's own name for it)."""
THOUGHTS = frozenset({"thinking", "redacted_thinking", "reasoning", "reasoning_content"})
"""The content blocks hosted models give their reasoning in: Claude and Gemini, OpenAI and LangChain itself, Bedrock."""


def estimate(text: str, chars_per_token: float = CHARS_PER_TOKEN) -> int:
    return int(len(text) / chars_per_token) + 1 if text else 0


def _is_thought(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") in THOUGHTS


def _thoughts(message: Any) -> list[dict[str, Any]]:
    content = getattr(message, "content", None)
    return [p for p in content if _is_thought(p)] if isinstance(content, list) else []


def _thought(block: dict[str, Any]) -> tuple[str, str]:
    """A block's reasoning in words, and as its provider sealed it."""
    inner = block.get("reasoning_content")
    block = {**block, **inner} if isinstance(inner, dict) else block
    said = block.get("thinking") or block.get("reasoning") or block.get("text") or "".join(
        str(p.get("text", "")) for p in block.get("summary") or [] if isinstance(p, dict))
    sealed = block.get("signature") or block.get("data") or block.get("encrypted_content")
    return str(said), str(sealed or "")


def reasoning_of(message: Any) -> str:
    """A reply's reasoning, as far as it can be read."""
    return str((getattr(message, "additional_kwargs", None) or {}).get(REASONING) or "") + "".join(
        _thought(block)[0] for block in _thoughts(message))


def has_reasoning(message: Any) -> bool:
    content = getattr(message, "content", None)
    return bool(_thoughts(message) or reasoning_of(message) or (isinstance(content, str) and "<think>" in content))


def without_reasoning(message: AIMessage) -> AIMessage:
    """A reply without what the model thought, its text and calls kept."""
    extra = {k: v for k, v in message.additional_kwargs.items() if k != REASONING}
    content: Any = message.content
    if isinstance(content, str):
        content = THINK.sub("", content).strip()
    elif thoughts := _thoughts(message):
        content = [p for p in content if not _is_thought(p)]
        if any(str(block.get("id", "")).startswith("rs_") for block in thoughts):
            content = [_unnamed(p) for p in content]
    return message.model_copy(update={"additional_kwargs": extra, "content": content or ""})


def _unnamed(block: Any) -> Any:
    """A part of an OpenAI reply without the name OpenAI keeps it under: by that it is refused when the reasoning it
    came with is missing."""
    if not isinstance(block, dict):
        return block
    if block.get("type") == "tool_call":  # LangChain's own form: its `id` is the call's
        return {**block, "extras": {k: v for k, v in (block.get("extras") or {}).items() if k != "item_id"}}
    return {k: v for k, v in block.items() if k != "id"}


def message_text(message: Any) -> str:
    """The text a chat message puts in the prompt: its reasoning, its content and its tool-call arguments."""
    content = getattr(message, "content", message)
    if isinstance(content, list):
        parts = [str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content if not _is_thought(p)]
        content = "".join(parts)
    calls = getattr(message, "tool_calls", None) or []
    return reasoning_of(message) + str(content) + "".join(str(c.get("args", "")) for c in calls)


def message_chars(message: Any) -> int:
    """How many characters a chat message puts in the prompt. Hosted models send little or none of their reasoning in
    words, and still read all of it: it counts as the tokens it took, or where those aren't told as long as its seal."""
    size = len(message_text(message))
    if not (thoughts := _thoughts(message)):
        return size
    told = ((getattr(message, "usage_metadata", None) or {}).get("output_token_details") or {}).get("reasoning")
    whole = int(told * CHARS_PER_TOKEN) if told else sum(max(map(len, _thought(block))) for block in thoughts)
    return size + max(0, whole - len(reasoning_of(message)))
