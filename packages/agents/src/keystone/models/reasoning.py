"""The chat model for OpenAI-compatible servers of your own. vLLM and others answer with a field of their own,
`reasoning`, and read it again in the history: a model that thinks between tool calls then goes on from what it worked
out, where it would start over. LangChain's `ChatOpenAI` keeps to OpenAI's own fields and drops it, so both directions
are added here. A reply that goes silent is given up too: a model that writes only marks nobody sees sends pieces all
the while, so no timeout of the connection ends it."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from time import monotonic
from typing import Any

from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI

from keystone.core.tokens import REASONING
from keystone.models.failures import ReplyStalledError


def _reasoning(message: Mapping[str, Any]) -> str | None:
    return message.get("reasoning") or message.get("reasoning_content") or None


def _says_something(chunk: ChatGenerationChunk) -> bool:
    message = chunk.message
    return bool(message.content or message.additional_kwargs.get(REASONING)
                or getattr(message, "tool_call_chunks", None) or (chunk.generation_info or {}).get("finish_reason"))


class LocalChatOpenAI(ChatOpenAI):
    """`ChatOpenAI` that keeps a reply's reasoning in `additional_kwargs` and sends it back with the history
    (`keep_reasoning`), and gives up a reply that has begun and then says nothing for `stall` seconds."""

    keep_reasoning: bool = True
    stall: float | None = None

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        last: float | None = None
        async for chunk in super()._astream(*args, **kwargs):
            now = monotonic()
            if _says_something(chunk):
                last = now
            elif last is not None and self.stall and now - last > self.stall:
                raise ReplyStalledError(f"the model's reply said nothing more for {now - last:.0f} seconds")
            yield chunk

    def _create_chat_result(self, response: Any, generation_info: dict[str, Any] | None = None) -> ChatResult:
        result = super()._create_chat_result(response, generation_info)
        raw = response if isinstance(response, dict) else response.model_dump()
        for made, choice in zip(result.generations, raw.get("choices") or [], strict=False):
            if self.keep_reasoning and (text := _reasoning(choice.get("message") or {})):
                made.message.additional_kwargs[REASONING] = text
        return result

    def _convert_chunk_to_generation_chunk(self, chunk: dict[str, Any], default_chunk_class: type,
                                           base_generation_info: dict[str, Any] | None) -> ChatGenerationChunk | None:
        made = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        choices = chunk.get("choices") or []
        if self.keep_reasoning and made is not None and choices and (text := _reasoning(choices[0].get("delta") or {})):
            made.message.additional_kwargs[REASONING] = text
        return made

    def _get_request_payload(self, input_: Any, *, stop: list[str] | None = None, **kwargs: Any) -> dict[str, Any]:
        payload: dict[str, Any] = super()._get_request_payload(input_, stop=stop, **kwargs)
        for message, sent in zip(self._convert_input(input_).to_messages(), payload.get("messages") or [],
                                 strict=False):
            if isinstance(message, AIMessage) and (text := message.additional_kwargs.get(REASONING)):
                sent["reasoning"] = text
        return payload
