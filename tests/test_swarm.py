"""Many helpers at work: a person sees each of them, stops one without the others, and names the list themselves."""

import asyncio
from collections.abc import Iterator
from typing import Any, TypedDict

import httpx
import pytest
from ag_ui.core import RunAgentInput, UserMessage
from langchain_core.messages import HumanMessage
from langgraph.graph import START, StateGraph
from pydantic import BaseModel

from keystone.agents import Keystone
from keystone.agents.frame import SHARED
from keystone.agents.members import stop_call
from keystone.agents.phases import Give, Phases, figure_of, handing_in
from keystone.agents.workflow import Work, named_by_person
from keystone.context.prompts import PromptParts, assemble
from keystone.core.display import DEFAULT_DISPLAY
from keystone.core.events import Event, subscribe
from keystone.core.results import InMemoryResultStore, Results
from keystone.core.run import RunContext
from keystone.core.specs import Orchestrator, Worker
from keystone.core.state import FINAL
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.testing.serving import running
from keystone.verify.protocols import CHECKS, CheckContext
from keystone.verify.schemas import schema_of

TOWNS = ["Bath", "York", "Leeds"]
ABOUT = [{"name": "about", "what": "topic"}]


class Member(TypedDict, total=False):
    messages: list[Any]
    keystone_final: Any


class Team:
    """A member that is a function, without a model."""

    def __init__(self, work: Any) -> None:
        self.graph = StateGraph(Member, context_schema=RunContext).add_node("n", work).add_edge(START, "n").compile()
        self.reader = Worker(name="reader", description="reads")

    def spec(self, name: str) -> Any:
        return self.reader

    def compiled(self, spec: Any) -> Any:
        return self.graph

    build = compiled


@pytest.fixture
def told() -> Iterator[list[Event]]:
    events: list[Event] = []
    leave = subscribe(events.append)
    yield events
    leave()


def fresh(lead: Any, question: str) -> RunContext:
    ctx = RunContext(thread_id="t")
    for key, kind in SHARED.items():
        ctx.services.setdefault(key, kind())
    ctx.services |= {"spec": lead, "question": question}
    return ctx


def asked(items: list[str]) -> Phases:
    return Phases.model_validate({"title": "Towns", "phases": [
        {"id": "read", "member": "reader", "items": items, "need": "Read about {item.name}.", "gives": ABOUT}]})


async def test_each_helper_is_seen_and_one_is_stopped_alone(told: list[Event]) -> None:
    began, go_on = asyncio.Event(), asyncio.Event()
    at_work: list[str] = []

    async def member(state: Member) -> dict[str, Any]:
        at_work.append(state["messages"][0].text)
        if len(at_work) == 3:
            began.set()
        await go_on.wait()
        return {FINAL: {"kind": "report", "object": {"about": "x"}, "flags": [], "figures": {}}}

    lead = Orchestrator(name="lead", members=["reader"])
    ctx = fresh(lead, "Compare Bath, York and Leeds")
    wanted = asked(TOWNS)
    assert named_by_person(ctx, wanted, []) is None
    working = asyncio.create_task(Work(ctx, Team(member), lead, wanted, 10).run())
    async with asyncio.timeout(5):
        await began.wait()
    started = {e.data["label"]: e.data["call_id"] for e in told if e.type == "workflow.piece_started"}
    assert list(started) == TOWNS
    assert stop_call(ctx, started["York"])
    assert not stop_call(ctx, started["York"])
    await asyncio.sleep(0)
    go_on.set()
    await working
    ended = {e.data["nr"]: e.data["status"] for e in told if e.type == "workflow.piece_ended"}
    assert ended == {1: "done", 2: "failed", 3: "done"}
    assert next(e.data["labels"] for e in told if e.type == "workflow.phase_started") == TOWNS
    rows = ctx.results.all("phase")[-1].value["rows"]
    assert "the person stopped" in rows[1]["problem"]


async def test_stopping_the_run_stops_every_helper() -> None:
    began, left = asyncio.Event(), []

    async def member(_: Member) -> dict[str, Any]:
        began.set()
        try:
            await asyncio.sleep(60)
        finally:
            left.append(1)
        return {}

    lead = Orchestrator(name="lead", members=["reader"])
    ctx = fresh(lead, "Compare Bath, York and Leeds")
    wanted = asked(TOWNS)
    named_by_person(ctx, wanted, [])
    working = asyncio.create_task(Work(ctx, Team(member), lead, wanted, 10).run())
    async with asyncio.timeout(5):
        await began.wait()
        working.cancel()
        await asyncio.gather(working, return_exceptions=True)
    assert len(left) == 3


def test_only_what_the_person_named_is_a_list() -> None:
    ctx = fresh(None, "Compare Bath and York")
    assert "Leeds" in str(named_by_person(ctx, asked(TOWNS), []))
    assert not ctx.results.all("phase")
    assert named_by_person(ctx, asked(TOWNS), [HumanMessage("and  leeds, please")]) is None


async def test_what_the_helpers_did_stays_with_the_chat() -> None:
    lead = Orchestrator(name="lead", description="d", members=["reader"], workflow=True, answer="text")
    reader = Worker(name="reader", description="reads")
    report = [call("submit_report", about=what) for what in ("baths", "walls")]
    phases = asked(["Bath", "York"]).model_dump(exclude_none=True, exclude_defaults=True)
    keystone = Keystone([lead, reader], models={"main": ScriptedChatModel(script=[
        call("run_phases", **phases), *report, "Both are towns."])})
    question = RunAgentInput(thread_id="t", run_id="r", state={}, tools=[], context=[], forwarded_props={},
                             messages=[UserMessage(id="m", role="user", content="Compare Bath and York")])
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    async with running(app) as url, httpx.AsyncClient(base_url=url, timeout=10) as http:
        said = (await http.post("/agents/lead", json=question.model_dump(mode="json", by_alias=True),
                                headers={"accept": "text/event-stream"})).text
        assert said.count("keystone.workflow.piece_ended") == 2, said
        found = (await http.get("/threads/t/workflows")).json()["workflows"]
        assert (await http.post("/threads/t/calls/x/stop")).json() == {"stopped": False}
    assert [(p["label"], p["status"]) for p in found[0]["pieces"]] == [("Bath", "done"), ("York", "done")]
    assert found[0]["title"] == "Towns"


class OwnReport(BaseModel):
    verdict: str


def test_a_piece_hands_in_its_fields_and_no_report_around_them() -> None:
    gives = [Give(name="about", what="topic")]
    alone = schema_of(handing_in(Worker(name="reader", description="reads"), gives, alone=True).report)
    assert set(alone.model_fields) == {"about", "caveats"}
    beside = schema_of(handing_in(Worker(name="reader", description="reads"), gives).report)
    assert {"about", "findings", "claims"} <= set(beside.model_fields)
    own = Worker(name="reader", description="reads", report={"schema": OwnReport})
    assert set(schema_of(handing_in(own, gives, alone=True).report).model_fields) == {"about", "verdict"}


def test_the_prompt_asks_a_piece_for_its_fields_only() -> None:
    said = assemble(PromptParts(fields=True))
    assert "with the fields it asks for" in said
    assert "with your findings" not in said


@pytest.mark.parametrize(("letter", "said", "unit", "value"), [
    ("Our oven draws 9 kW.", "9 ({reader1.x1.text})", "quantity:kW", 9),
    ("Our oven draws 9 kW.", "9", "quantity:kW", 9),
    ("Our oven draws 9 kW.", "9000 ({reader1.x1.text})", "quantity:W", 9000),
    ("Our oven draws 9 kW.", "9 ({reader1.x1.text})", "quantity:W", 9000),
    ("Two hot plates for 3 days: 7 kW.", "{reader1.x1.text}", "quantity:kW", 7),
    ("Two hot plates for 3 days: 7 kW.", "7 ({reader1.p1.text})", "quantity:kW", 7),
    ("Our oven draws 9 kW.", "9000", None, 9000),
    ("Our oven draws 9 kW.", "9 kW", None, 9),
    ("Three freezers, day and night.", "3 ({reader1.x1.text})", None, 3),
])
def test_code_finds_the_number_in_what_the_piece_read(letter: str, said: str, unit: str | None, value: float) -> None:
    results = Results(InMemoryResultStore())
    results.child("reader1").add("text", {"text": letter})
    found = figure_of(said, results, DEFAULT_DISPLAY, unit, "reader1")
    assert not isinstance(found, str), found
    assert found[0] == value
    assert found[2] == "reader1.x1.text"


@pytest.mark.parametrize(("letter", "said"), [
    ("Our oven draws 9 kW.", "11 ({reader1.x1.text})"),
    ("Our oven draws 9 kW.", "11"),
    ("A stall of 4 m, no power.", "{reader1.x1.text}"),
    ("The oven takes 9 kW, the fridge 2 kW.", "{reader1.x1.text}"),
])
def test_a_number_the_piece_did_not_read_is_refused(letter: str, said: str) -> None:
    results = Results(InMemoryResultStore())
    results.child("reader1").add("text", {"text": letter})
    assert isinstance(figure_of(said, results, DEFAULT_DISPLAY, "quantity:kW", "reader1"), str)


def test_a_zero_that_stands_nowhere_is_none() -> None:
    results = Results(InMemoryResultStore())
    results.child("reader1").add("text", {"text": "Books about the sea. No power needed."})
    assert figure_of("0 ({reader1.x1.text})", results, DEFAULT_DISPLAY, None, "reader1") == (None, None, None)


def test_a_figure_that_stands_nowhere_goes_back_to_the_piece() -> None:
    results = Results(InMemoryResultStore())
    results.add("text", {"text": "Our oven draws 9 kW."})
    gives = [Give(name="power", what="power needed", kind="figure", unit="quantity:kW")]
    spec = handing_in(Worker(name="reader", description="reads"), gives, alone=True)
    assert spec.report.checks["handed"] == "send_back"
    form, ctx = schema_of(spec.report), CheckContext(results)
    assert [i.path for i in CHECKS.get("handed")(form(power="11"), ctx)] == ["power"]
    assert CHECKS.get("handed")(form(power="9000"), ctx)
    assert not CHECKS.get("handed")(form(power="9"), ctx)
