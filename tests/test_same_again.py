"""An agent that asks a tool the same thing over and over is told to use what it holds."""

from typing import Any

from langchain_core.tools import StructuredTool

from keystone.agents import Keystone
from keystone.core.specs import Worker
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call


async def times_run(brought: list[int], *others: Any, **meta: Any) -> int:
    """How often the tool ran, when a model calls it as often as `brought` is long."""
    ran = 0

    def loans(branch: str) -> dict[str, int]:
        """Loans of a branch."""
        nonlocal ran
        ran += 1
        return {"loans": brought[ran - 1]}

    def lend(book: str) -> str:
        """Lend a book."""
        return "lent"

    tools = [with_meta(StructuredTool.from_function(loans), **meta), with_meta(
        StructuredTool.from_function(lend), risk="write")]
    script = [call("loans", branch="Harbour") for _ in brought]
    for at, step in others:
        script.insert(at, step)
    model = ScriptedChatModel(script=[*script, "Done."])
    ks = Keystone([Worker(name="desk", description="d", tools=tools, report="text")],  # type: ignore[list-item]
                  models={"main": model})
    await ks.ask("How many loans has Harbour?", thread_id="t")
    return ran


async def test_the_third_equal_call_after_two_equal_answers_is_not_made() -> None:
    assert await times_run([7, 7, 7, 7]) == 2


async def test_a_different_answer_starts_the_count_anew() -> None:
    assert await times_run([7, 8, 8, 9]) == 3


async def test_a_tool_that_is_polled_may_say_the_same_often() -> None:
    assert await times_run([0, 0, 0, 1], polled=True) == 4


async def test_a_text_is_not_searched_without_end() -> None:
    def page() -> dict[str, str]:
        """The page."""
        return {"url": "https://example.com/a", "text": "The pier is open.\nIt is old."}

    searches = [call("read_back", id="{p1}", search=f"word {n}") for n in range(13)]
    model = ScriptedChatModel(script=[call("page"), *searches, "It is open."])
    ks = Keystone([Worker(name="desk", description="d", tools=[StructuredTool.from_function(page)],
                          report="text")], models={"main": model})
    await ks.ask("Is the pier open?")
    told = [str(m.content) for m in model.seen[-1] if m.type == "tool"]
    assert sum("not searched again" in one for one in told) == 3
    assert "finish now" in str([m.content for m in model.seen[-1]])
