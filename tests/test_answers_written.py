"""An answer from its first draft to what the person reads."""

import time
from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel

from keystone.agents import Keystone
from keystone.agents.evidence import _stretches, same_text
from keystone.agents.steering import steer
from keystone.core.display import DEFAULT_DISPLAY, figure
from keystone.core.question import NO_SAID, without_yes
from keystone.core.run import RunContext, current
from keystone.core.specs import Worker
from keystone.core.tooling import Runtime, own_tool
from keystone.models.forms import reply
from keystone.models.scripted import ScriptedChatModel, call
from keystone.verify.edits import changed
from keystone.verify.render import data_as_of
from keystone.verify.schemas import Answer


def desk(script: list[Any], *, in_text: bool = True, tools: Any = ()) -> tuple[Keystone, ScriptedChatModel]:
    model = ScriptedChatModel(script=script)
    how: dict[str, Any] = {"report": "text"} if in_text else {}
    return Keystone([Worker(name="desk", description="d", tools=list(tools), **how)], models={"main": model}), model


@pytest.mark.parametrize("remark", [
    "I have corrected the references as asked.", "Here is the corrected report:",
    "Understood. I've now fixed the figures:\n\n---"])
async def test_a_remark_to_the_checker_is_not_read(remark: str) -> None:
    keystone, _ = desk(["Harbour lent {p9.total} books.", f"{remark}\n\nHarbour lent most of the books."])
    assert (await keystone.ask("Which branch lent most?")).text.startswith("Harbour lent most of the books.")


async def test_a_first_answer_may_speak_of_what_was_corrected() -> None:
    said = "I have corrected the entry in the catalogue. It is on the shelf again."
    keystone, _ = desk([said])
    assert (await keystone.ask("Is it done?")).text.startswith(said)


async def test_an_earlier_answer_is_shown_as_it_was_given() -> None:
    keystone, model = desk(["The harbour.", "The hill."])
    for asked in ("Which lent most?", "And which least?"):
        await keystone.ask(asked, thread_id="t")
    sent = model.seen[-1]
    assert not [m for m in sent if isinstance(m, AIMessage) and m.tool_calls]
    assert [str(m.text) for m in sent if isinstance(m, AIMessage)] == ["The harbour."]


async def test_a_model_that_writes_nothing_leaves_a_word() -> None:
    keystone, _ = desk([""] * 4)
    reply = await keystone.ask("Which branch lent most?")
    assert "No answer came of this" in reply.text
    assert [f.split(":")[0] for f in reply.flags] == ["empty"]


@pytest.mark.parametrize("in_text", [True, False])
async def test_a_message_sent_while_the_answer_is_written_is_read(in_text: bool) -> None:
    runs: list[RunContext] = []

    async def look(runtime: Runtime) -> str:
        """Look."""
        runs.append(current(runtime))
        return "seen"

    def handed_in(said: str) -> Any:
        return AIMessage(said) if in_text else call("submit_report", findings=[said])

    def writes(_: Any) -> Any:
        steer(runs[0], "only the harbour, please")
        return handed_in("Harbour and hill.")

    keystone, model = desk([call("look"), writes, handed_in("Harbour.")], in_text=in_text, tools=[own_tool(look)])
    answer = await keystone.ask("Which branches are open?")
    assert "hill" not in answer.text
    assert any("only the harbour, please" in str(m.text) for m in model.seen[-1] if isinstance(m, HumanMessage))


def test_a_list_written_anew_stands_as_written() -> None:
    draft = {"findings": ["a", "b", "c"], "caveats": ["x"]}
    fields = ["findings", "caveats"]
    assert changed(draft, {"findings": ["a", "c"], "findings[2]": None}, fields) == (
        {"findings": ["a", "c"], "caveats": ["x"]}, [])
    assert changed(draft, {"findings": ["a", None, "c"]}, fields)[0]["findings"] == ["a", "c"]
    assert changed(draft, {"findings": ["a"], "findings[0]": "z"}, fields)[1]


class Branches(BaseModel):
    names: list[str]
    open: dict[str, bool]


@pytest.mark.parametrize("args", [
    {"names": '["harbour", "hill"]', "open": '{"harbour": true}'},
    {"names": ["harbour", "hill"], "open": "{'harbour': True}"}])
async def test_a_form_whose_lists_came_as_text_is_not_asked_for_again(args: dict[str, Any]) -> None:
    model = ScriptedChatModel(script=[AIMessage("", tool_calls=[{"name": "Branches", "args": args, "id": "1"}])])
    models = Keystone([Worker(name="desk", description="d")], models={"main": model}).models
    read = await reply(models, None, "task", "said", Branches, person="p")
    assert (read.names, read.open) == (["harbour", "hill"], {"harbour": True})


def test_words_that_are_no_yes_are_not_lost() -> None:
    assert without_yes("no thanks.", NO_SAID) == "The person answered: no thanks.."
    asked = without_yes("How many books did the hill lend?", NO_SAID)
    assert "newest message" in asked
    assert "How many books did the hill lend?" in asked


@pytest.mark.parametrize(("value", "unit", "reads"), [
    (-0.04, "percent", "-0.04%"), (0.004, "percent", "0.004%"), (0.0004, "percent", "<0.001%"), (0, "percent", "0%"),
    ("2026-12-24", "datetime", "24 Dec 2026"), ("2026-12-24T09:30:00", "datetime", "24 Dec 2026 09:30")])
def test_small_figures_and_days(value: Any, unit: str, reads: str) -> None:
    assert figure(value, unit, DEFAULT_DISPLAY).replace("0.0%", "0%") == reads


def test_long_pages_are_compared_in_little_time() -> None:
    pages = [" ".join(f"w{i * k}" for i in range(3000)) for k in range(1, 13)]
    _stretches.cache_clear()
    begun = time.perf_counter()
    assert sum(same_text(a, b) for a in pages for b in pages) == len(pages)
    for page in pages:
        _stretches(page)
    assert _stretches.cache_info().misses == len(pages)
    assert time.perf_counter() - begun < 5


@pytest.mark.parametrize(("days", "reads"), [
    ([15, 24], "15 Dec 2026 to 24 Dec 2026"), ([24, 24], "24 Dec 2026 09:00 UTC")])
def test_figures_of_several_days_say_so(days: list[int], reads: str) -> None:
    ctx = RunContext()
    held = [ctx.results.add("tool", {"total": day}, measured_at=datetime(2026, 12, day, 9, tzinfo=UTC)) for day in days]
    answer = Answer(summary=" and ".join(f"{{{result.id}.total}}" for result in held))
    assert data_as_of(answer, ctx.results, ctx.display) == reads
