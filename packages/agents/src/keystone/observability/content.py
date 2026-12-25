"""What was asked, read and answered, in the form OpenTelemetry's GenAI conventions give it: messages made of parts, as
JSON. Every text is cut to a length and has its secrets taken out."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.types import Command

from keystone.observability.masking import Masks

ROLES = {"human": "user", "ai": "assistant", "tool": "tool", "system": "system"}


class Contents:
    def __init__(self, masks: Masks, most_chars: int) -> None:
        self.masks = masks
        self.most_chars = most_chars

    def text(self, value: Any) -> str:
        """One text, or anything else as JSON."""
        said = value if isinstance(value, str) else json.dumps(self.masks.all_of(value), ensure_ascii=False,
                                                               default=str)
        said = self.masks.text(said)
        return said if len(said) <= self.most_chars else said[:self.most_chars] + "…"

    def said(self, role: str, text: str) -> str:
        """One message of plain text."""
        return self._json([{"role": role, "parts": [self._part(text)]}])

    def instructions(self, messages: Sequence[BaseMessage]) -> str | None:
        parts = [self._part(m.text) for m in messages if m.type == "system"]
        return self._json(parts) if parts else None

    def messages(self, messages: Sequence[BaseMessage]) -> str:
        """Messages without the system's, which stand apart."""
        return self._json([{"role": ROLES.get(m.type, m.type), "parts": self._parts(m)}
                           for m in messages if m.type != "system"])

    def result(self, output: Any) -> str:
        """What a tool gave: the text its agent read."""
        if isinstance(output, Command):
            update = output.update if isinstance(output.update, dict) else {}
            output = "\n".join(m.text for m in update.get("messages") or [] if isinstance(m, BaseMessage))
        return self.text(output.text if isinstance(output, BaseMessage) else output)

    def _part(self, text: str) -> dict[str, Any]:
        return {"type": "text", "content": self.text(text)}

    def _parts(self, message: BaseMessage) -> list[dict[str, Any]]:
        if isinstance(message, ToolMessage):
            return [{"type": "tool_call_response", "id": message.tool_call_id, "response": self.text(message.text)}]
        parts = [self._part(message.text)] if message.text else []
        calls = message.tool_calls if isinstance(message, AIMessage) else []
        return parts + [{"type": "tool_call", "id": call.get("id"), "name": call["name"],
                         "arguments": self.text(call["args"])} for call in calls]

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)
