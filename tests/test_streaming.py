"""What a client is sent while several members work, and how its answers find their questions."""

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from ag_ui.core import ResumeEntry, RunAgentInput, UserMessage
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool

from keystone.agents import Keystone
from keystone.core.principal import ANONYMOUS, thread_key
from keystone.core.question import NO_SAID, asked, wait_for
from keystone.core.run import current
from keystone.core.specs import Orchestrator, Worker
from keystone.core.tooling import Runtime, own_tool
from keystone.models.scripted import ScriptedChatModel, call, calls
from keystone.server.agui import KeystoneAGUIAgent

KEY = thread_key(ANONYMOUS, "t")


class Pieces(ScriptedChatModel):
    """Writes the arguments of its calls a few letters at a time, as servers send them: the name with the first piece
    of the arguments, and an empty piece in the middle."""

    async def _astream(self, messages: Any, stop: Any = None, run_manager: Any = None, **_: Any
                       ) -> AsyncIterator[ChatGenerationChunk]:
        said = self._next(messages)
        id_ = f"m{id(self)}-{len(self.seen)}"

        def piece(**more: Any) -> ChatGenerationChunk:
            return ChatGenerationChunk(message=AIMessageChunk(content="", id=id_, **more))

        for index, made in enumerate(said.tool_calls):
            text = json.dumps(made["args"])
            for at in range(0, len(text), 4):
                first = at == 0
                yield piece(tool_call_chunks=[{"name": made["name"] if first else None, "args": text[at:at + 4],
                                               "id": made["id"] if first else None, "index": index,
                                               "type": "tool_call_chunk"}])
                yield piece()
        if said.content:
            yield ChatGenerationChunk(message=AIMessageChunk(content=said.content, id=id_))
        yield piece(response_metadata={"finish_reason": "stop"})


def question(run: str = "r", **more: Any) -> RunAgentInput:
    said = {"messages": [UserMessage(id="q", role="user", content="Which is larger?")], **more}
    return RunAgentInput(**{"thread_id": "t", "run_id": run, "state": {}, "tools": [], "context": [],
                            "forwarded_props": {}, **said})


async def test_two_members_at_once_keep_their_calls_apart() -> None:
    @tool
    def look(name: str) -> str:
        """Look."""
        return "seen"

    lead = Pieces(script=[calls(("delegate", {"member": "one", "need": "look at the harbour"}),
                                ("delegate", {"member": "two", "need": "look at the hill"})),
                          call("submit_answer", summary="Done.")])
    names = {"one": "harbour " * 6, "two": "hill " * 9}
    members = {name: Pieces(script=[call("look", name=place), "Seen."]) for name, place in names.items()}
    keystone = Keystone([Orchestrator(name="lead", description="d", members=[*names]),
                         *(Worker(name=n, description="d", report="text", tools=[look], model=n) for n in names)],
                        models={"main": lead, **members})
    sent: dict[str, str] = {}
    ended: list[str] = []
    async for event in KeystoneAGUIAgent(keystone=keystone, agent="lead").run(question()):
        if event.type == "TOOL_CALL_START":
            sent[event.tool_call_id] = ""
        elif event.type == "TOOL_CALL_ARGS":
            sent[event.tool_call_id] += event.delta
        elif event.type == "TOOL_CALL_END":
            ended.append(event.tool_call_id)
    read = [json.loads(text) for text in sent.values()]
    assert [r["name"] for r in read if "name" in r] in ([*names.values()], [*names.values()][::-1])
    assert [r["member"] for r in read if "member" in r] == ["one", "two"]
    assert sorted(ended) == sorted(sent)


@pytest.fixture
def asks_twice() -> tuple[Keystone, list[str]]:
    heard: list[str] = []

    async def ask(about: str, runtime: Runtime) -> str:
        """Ask the person."""
        said = wait_for(asked(current(runtime), f"Which {about}?"))
        heard.append(f"{about}: {said}")
        return said

    model = ScriptedChatModel(script=[calls(("ask", {"about": "branch"}), ("ask", {"about": "year"})), "Thank you."])
    spec = Worker(name="desk", description="d", report="text", tools=[own_tool(ask)])
    return Keystone([spec], models={"main": model}), heard


async def waiting(keystone: Keystone, input: RunAgentInput) -> dict[str, str]:
    """What the chat waits for after this, by question."""
    async for _ in KeystoneAGUIAgent(keystone=keystone, agent="desk").run(input):
        pass
    state = await (await keystone.graph_of(KEY, "desk")).aget_state({"configurable": {"thread_id": KEY}})
    return {i.value["question"]: i.id for i in state.interrupts}


@pytest.mark.parametrize("one_by_one", [True, False])
async def test_each_answer_goes_to_its_own_question(asks_twice: tuple[Keystone, list[str]], one_by_one: bool) -> None:
    keystone, heard = asks_twice
    waits = await waiting(keystone, question())
    assert set(waits) == {"Which branch?", "Which year?"}
    answers = [ResumeEntry(interrupt_id=waits[asks], status="resolved", payload=said)
               for asks, said in (("Which year?", "2026"), ("Which branch?", "the harbour"))]
    if one_by_one:
        assert set(await waiting(keystone, question("r2", messages=[], resume=answers[:1]))) == {"Which branch?"}
        answers = answers[1:]
    assert await waiting(keystone, question("r3", messages=[], resume=answers)) == {}
    assert {"branch: the harbour", "year: 2026"} <= set(heard)


async def test_a_question_closed_without_an_answer_is_a_no(asks_twice: tuple[Keystone, list[str]]) -> None:
    keystone, heard = asks_twice
    waits = await waiting(keystone, question())
    closed = [ResumeEntry(interrupt_id=id_, status="cancelled") for id_ in waits.values()]
    assert await waiting(keystone, question("r2", messages=[], resume=closed)) == {}
    assert {f"branch: {NO_SAID}", f"year: {NO_SAID}"} <= set(heard)
