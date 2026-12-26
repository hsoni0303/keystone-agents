"""Answer now: a model that is still only thinking is given up."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from keystone.agents import Keystone
from keystone.core.specs import Worker
from keystone.models.scripted import ScriptedChatModel


class Thinks(ScriptedChatModel):
    """Its first reply opens with `opening` and then takes for ever, or as long as `rest` says."""

    streaming: bool = True
    opening: str = ""
    rest: float = 60.0

    async def _astream(self, messages: Any, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        said = str(self._next(messages).text)
        if len(self.seen) == 1:
            yield ChatGenerationChunk(message=AIMessageChunk(
                self.opening, additional_kwargs={"reasoning_content": "Let me see."}))
            await asyncio.sleep(self.rest)
        chunk = ChatGenerationChunk(message=AIMessageChunk(said))
        if manager := kwargs.get("run_manager"):
            await manager.on_llm_new_token(said, chunk=chunk)
        yield chunk


async def asked(model: Thinks) -> str:
    keystone = Keystone([Worker(name="desk", description="d", report="text")], models={"main": model})
    asking = asyncio.create_task(keystone.ask("Which branch is open?", thread_id="t"))
    while not model.seen:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)
    assert keystone.answer_now("t")
    return (await asyncio.wait_for(asking, 5)).text


async def test_a_model_that_only_thinks_is_asked_again_at_once() -> None:
    model = Thinks(streaming=True, script=["Never read.", "The harbour branch."])
    assert await asked(model) == "The harbour branch."
    assert "wants the answer now" in str(model.seen[1][-1].content)


async def test_a_reply_that_says_something_is_kept() -> None:
    model = Thinks(streaming=True, script=["bour branch."], opening="The har", rest=0.4)
    assert await asked(model) == "The harbour branch."
