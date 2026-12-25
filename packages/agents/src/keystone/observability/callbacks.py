"""Model and tool calls, as LangChain tells of them. The handler reaches every call of a run, however deep, through a
context variable (LangChain's own way for its tracers), so no agent passes it around."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult
from langchain_core.tracers.context import register_configure_hook
from langgraph.errors import GraphBubbleUp

from keystone.core.holding import was_refused
from keystone.models import Used, reply_in, used_by
from keystone.observability.work import CANCELLED, FAILED, OK, REFUSED, WAITING, Work

if TYPE_CHECKING:
    from keystone.observability.watching import Watch

HANDLER: ContextVar[Calls | None] = ContextVar("keystone_calls", default=None)
register_configure_hook(HANDLER, inheritable=True)


class Calls(BaseCallbackHandler):
    """Begins and ends the work of a `Watch` for each call. Run inline, its methods run in the task of the call itself,
    so what a tool does counts as inside it."""

    run_inline = True

    def __init__(self, watch: Watch) -> None:
        self.watch = watch
        self._open: dict[UUID, Work] = {}

    @property
    def ignore_chain(self) -> bool:
        """Graph nodes are not work of their own."""
        return True

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[BaseMessage]], *, run_id: UUID,
                            metadata: dict[str, Any] | None = None, **more: Any) -> None:
        about, asked = metadata or {}, more.get("invocation_params") or {}
        provider = str(about.get("ls_provider") or "unknown")
        name = str(about.get("ls_model_name") or asked.get("model") or asked.get("model_name") or provider)
        self._open[run_id] = self.watch.begin("model", name, facts={
            "provider": provider, "temperature": about.get("ls_temperature"), "max_tokens": about.get("ls_max_tokens"),
            "price": self.watch.price_of(about), "said": messages[0] if messages else []})

    def on_llm_new_token(self, token: Any, *, run_id: UUID, **_: Any) -> None:
        work = self._open.get(run_id)
        if work is not None:
            work.facts.setdefault("first", work.elapsed())

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **_: Any) -> None:
        reply = reply_in(response)
        about = getattr(reply, "response_metadata", None) or {}
        used = used_by(reply) or Used()
        price = self._open[run_id].facts["price"] if run_id in self._open else None
        self._ends(run_id, OK, gave=reply, cost=used.at(price).cost if price is not None else None,
                   answered_by=about.get("model_name") or about.get("model"),
                   response_id=about.get("id") or getattr(reply, "id", None),
                   finish=about.get("finish_reason") or about.get("stop_reason"),
                   tokens={"in": used.read, "out": used.written, "cached": used.cached, "stored": used.stored,
                           "reasoning": used.reasoning})

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **_: Any) -> None:
        self._ends(run_id, FAILED, error)

    def on_tool_start(self, serialized: dict[str, Any], input_str: str, *, run_id: UUID,
                      inputs: dict[str, Any] | None = None, tool_call_id: str | None = None, **_: Any) -> None:
        self._open[run_id] = self.watch.begin("tool", str((serialized or {}).get("name") or "tool"), facts={
            "tool_call_id": tool_call_id, "said": inputs if inputs is not None else input_str}, enter=True)

    def on_tool_end(self, output: Any, *, run_id: UUID, **_: Any) -> None:
        self._ends(run_id, REFUSED if was_refused(output) else OK, gave=output)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **_: Any) -> None:
        self._ends(run_id, WAITING if isinstance(error, GraphBubbleUp) else FAILED, error)

    def _ends(self, run_id: UUID, outcome: str, error: BaseException | None = None, **facts: Any) -> None:
        work = self._open.pop(run_id, None)
        if work is not None:
            work.facts |= facts
            outcome = CANCELLED if isinstance(error, asyncio.CancelledError) else outcome
            self.watch.end(work, outcome, error if outcome == FAILED else None)
