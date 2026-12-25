"""Writing down what a run does while it runs: LangChain's callbacks see every call to a model and to a tool, at any
depth of the team, and keystone's events say which member was asked."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.tracers.context import register_configure_hook
from langgraph.errors import GraphBubbleUp

from keystone.core.events import Event, subscribe
from keystone.core.holding import answers_in, was_refused
from keystone.core.http import is_transient
from keystone.core.state import EDITING, SUBMITTING
from keystone.evals.conversation import Step, asked_member

_RECORDER: ContextVar[Recorder | None] = ContextVar("keystone_eval_recorder", default=None)
OWN = frozenset({*SUBMITTING, *EDITING, "hand_off"})
"""The calls with which an agent hands in its answer: they are no step on the way to it."""
SHOWN = 2_000
"""Characters kept of what a tool answered."""


class Recorder(BaseCallbackHandler):
    def __init__(self) -> None:
        super().__init__()
        self.began = time.monotonic()
        self.steps: dict[str, Step] = {}
        self.offered: set[str] = set()
        self._tools: dict[UUID, str] = {}
        """Running tools, by LangChain's id of the call; the model's own id of it is the step's."""

    def _now(self) -> float:
        return time.monotonic() - self.began

    def _end(self, id_: str, **changes: Any) -> None:
        if (step := self.steps.get(id_)) is not None:
            self.steps[id_] = step.model_copy(update={"seconds": self._now() - step.start, **changes})

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[BaseMessage]], *, run_id: UUID,
                            metadata: dict[str, Any] | None = None, **kwargs: Any) -> None:
        about = metadata or {}
        self.offered |= {str(f.get("name")) for t in (kwargs.get("invocation_params") or {}).get("tools") or []
                         if isinstance(f := t.get("function", t), dict)}
        self.steps[str(run_id)] = Step(kind="model", name=str(about.get("ls_model_name") or "model"), id=str(run_id),
                                       agent=str(about.get("lc_agent_name") or ""), start=self._now())

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        said = next((g for gs in response.generations for g in gs if isinstance(g, ChatGeneration)), None)
        if said is None:
            return
        used = getattr(said.message, "usage_metadata", None) or {}
        self._end(str(run_id), tokens_in=used.get("input_tokens", 0), tokens_out=used.get("output_tokens", 0))
        agent = self.steps[str(run_id)].agent if str(run_id) in self.steps else ""
        for call in getattr(said.message, "tool_calls", None) or []:
            if call["name"] not in OWN:
                self.steps[call["id"]] = Step(kind="tool", name=call["name"], args=call["args"], agent=agent, ran=False,
                                              id=call["id"], start=self._now())

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(str(run_id), failed=True, lost=is_transient(error))

    def on_tool_start(self, serialized: dict[str, Any], input_str: str, *, run_id: UUID,
                      metadata: dict[str, Any] | None = None, inputs: dict[str, Any] | None = None,
                      tool_call_id: str | None = None, **kwargs: Any) -> None:
        name, id_ = str((serialized or {}).get("name")), tool_call_id or str(run_id)
        if name in OWN:
            return
        self._tools[run_id] = id_
        self.steps[id_] = Step(kind="tool", name=name, args=inputs or {}, id=id_, start=self._now(),
                               agent=str((metadata or {}).get("lc_agent_name") or ""))

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        said = "\n".join(str(m.text) for m in answers_in(output))
        self._end(self._tools.pop(run_id, ""), failed=was_refused(output), returned=said[:SHOWN])

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(self._tools.pop(run_id, ""), failed=not isinstance(error, GraphBubbleUp))

    def gave(self, call_id: str, name: str, args: dict[str, Any], returned: str = "") -> None:
        """The case gave this call's result. After a yes the call itself was made before this recording began."""
        self.steps.setdefault(call_id, Step(kind="tool", name=name, args=args, id=call_id, start=self._now()))
        self._end(call_id, ran=True, given=True, returned=returned[:SHOWN])

    def on_event(self, event: Event) -> None:
        """A member of the team that was asked, and when it had reported."""
        if _RECORDER.get() is not self or not event.type.startswith("delegation."):
            return
        step = asked_member(event.agent, event.call_id, event.data, self._now())
        if event.type == "delegation.finished":
            self._end(step.id, failed=event.data.get("status") == "failed")
        else:
            self.steps[step.id] = step


register_configure_hook(_RECORDER, inheritable=True)


@contextmanager
def recording() -> Iterator[Recorder]:
    """Everything done inside this block, by whatever is started in it."""
    recorder = Recorder()
    token, unsubscribe = _RECORDER.set(recorder), subscribe(recorder.on_event)
    try:
        yield recorder
    finally:
        unsubscribe()
        _RECORDER.reset(token)


def recorder() -> Recorder | None:
    return _RECORDER.get()
