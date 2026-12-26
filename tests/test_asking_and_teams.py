"""Questions that wait, runs that several servers know of, and members that share their work."""

import asyncio
from types import SimpleNamespace
from typing import Any, TypedDict

import httpx
import pytest
from ag_ui.core import RunAgentInput, UserMessage
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.graph import START, StateGraph

from keystone.agents import Keystone, plans
from keystone.agents.frame import SHARED, RunFrame
from keystone.agents.ledger import Plan, Step, ledger
from keystone.agents.members import call_member
from keystone.agents.phases import Phases
from keystone.agents.workflow import Work, _too_many
from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.core.specs import Orchestrator, Worker
from keystone.core.state import FINAL, STILL_OURS
from keystone.core.tooling import meta_of, with_meta
from keystone.core.workflow import WorkflowSettings
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.server.queue import Queues
from keystone.server.runs import RunRegistry
from keystone.server.upkeep import Upkeep
from keystone.storage import QueuesHere
from keystone.testing.serving import running
from keystone.verify.middleware import _no_hand_off


class Member(TypedDict, total=False):
    messages: list[Any]
    keystone_final: Any


class Team:
    """Members that are a function each, without a model."""

    def __init__(self, work: Any, *specs: Any) -> None:
        self.graph = StateGraph(Member, context_schema=RunContext).add_node("n", work).add_edge(START, "n").compile()
        self.specs = {spec.name: spec for spec in specs}

    def spec(self, name: str) -> Any:
        return self.specs[name]

    def compiled(self, spec: Any) -> Any:
        return self.graph

    build = compiled


def fresh(lead: Any = None) -> RunContext:
    ctx = RunContext(thread_id="t")
    for key, kind in SHARED.items():
        ctx.services.setdefault(key, kind())
    ctx.services["spec"] = lead
    return ctx


def workers(*names: str) -> list[Any]:
    return [Worker(name=name, description=name) for name in names]


def clerk(script: list[Any], done: list[str]) -> tuple[Keystone, ScriptedChatModel]:
    @tool
    def send_letter(to: str) -> str:
        """Send a letter."""
        done.append(to)
        return "sent"

    spec = Worker(name="desk", description="d", report="text", tools=[with_meta(send_letter, risk="write")])
    model = ScriptedChatModel(script=script)
    return Keystone([spec], models={"main": model}), model


async def test_a_new_question_is_answered_while_an_approval_waits() -> None:
    done: list[str] = []
    keystone, _ = clerk([call("send_letter", to="Ann"), "Hello again."], done)
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))

    def asked(run: str, *texts: str) -> dict[str, Any]:
        messages = [UserMessage(id=f"m{n}", role="user", content=text) for n, text in enumerate(texts)]
        return RunAgentInput(thread_id="t", run_id=run, state={}, tools=[], context=[], forwarded_props={},
                             messages=messages).model_dump(mode="json", by_alias=True)

    async with running(app) as url, httpx.AsyncClient(base_url=url, headers={"accept": "text/event-stream"},
                                                      timeout=10) as http:
        first = (await http.post("/agents/desk", json=asked("r1", "write to Ann"))).text
        second = (await http.post("/agents/desk", json=asked("r2", "write to Ann", "good morning"))).text
    assert "send_letter" in first
    assert "keystone.tool.called" not in first  # nothing runs before the yes
    assert "Hello again." in second
    assert done == []


@pytest.mark.parametrize("lost_when", ["before", "while saving"])
async def test_a_run_another_server_has_changes_nothing(lost_when: str) -> None:
    sent, saved = [], []

    async def ours() -> bool:
        return lost_when == "while saving" and not saved

    class Keeper:
        async def save(self) -> None:
            saved.append(1)

    async def handler(_: Any) -> ToolMessage:
        sent.append(1)
        return ToolMessage("done", tool_call_id="c", name="send")

    ctx = RunContext()
    ctx.services[STILL_OURS] = ours
    ctx.keeper = Keeper()  # type: ignore[assignment]
    request: Any = SimpleNamespace(tool=None, tool_call={"id": "c", "name": "send"})
    with pytest.raises(asyncio.CancelledError):
        await RunFrame._written(request, handler, ctx)
    assert sent == []


async def test_a_sign_in_that_hangs_does_not_stop_the_heartbeat() -> None:
    class Records:
        lost_after, beats = 0.15, 0

        async def beat(self) -> set[Any]:
            self.beats += 1
            return set()

        async def adopt(self, _: Any) -> list[Any]:
            return []

        async def tidy(self, _: float) -> None: ...

        async def latest(self, _: str) -> None: ...

    async def again(_: Any) -> None:
        await asyncio.sleep(60)

    async def start(*_: Any) -> None: ...

    records, store = Records(), QueuesHere()
    runs = RunRegistry(records=records)  # type: ignore[arg-type]
    queues = Queues(runs, start, store=store, again=again)  # type: ignore[arg-type]
    async with store.held("t") as held:
        held.update({"items": [{"id": "1", "text": "x", "agent": "a", "thread_id": "t",
                                "person": {"person": {}, "had_token": True}}], "paused": None, "unread": []})
    watching = asyncio.create_task(Upkeep(runs, queues, None, []).watch())  # type: ignore[arg-type]
    await asyncio.sleep(0.6)
    watching.cancel()
    assert records.beats >= 6


async def test_an_answer_goes_to_the_agent_that_asked() -> None:
    done: list[str] = []

    @tool
    def send_letter(to: str) -> str:
        """Send a letter."""
        done.append(to)
        return "sent"

    send = with_meta(send_letter, risk="write")
    desks = [Worker(name=name, description=name, report="text", tools=tools)
             for name, tools in (("shop", []), ("support", [send]))]
    model = ScriptedChatModel(script=[call("send_letter", to="Ann"), "Finished."])
    keystone = Keystone(desks, models={"main": model}, entry=["shop", "support"])
    assert (await keystone.ask("write to Ann", agent="support", thread_id="t")).waiting
    await keystone.resume({"decisions": [{"type": "approve"}]}, thread_id="t")
    assert done == ["Ann"]


@pytest.mark.parametrize(("own_limit", "most"), [(None, 2), (3, 5)])
async def test_a_team_has_one_limit(own_limit: int | None, most: int) -> None:
    now, seen = 0, 0

    async def member(_: Member) -> dict[str, Any]:
        nonlocal now, seen
        now += 1
        seen = max(seen, now)
        await asyncio.sleep(0.05)
        now -= 1
        return {FINAL: {"kind": "report", "object": {"findings": ["x"]}}}

    names = ("sales", "stock", "service")
    lead = Orchestrator(name="lead", max_parallel=2, members=[
        "sales", "stock", {"agent": "service", "max_parallel": own_limit} if own_limit else "service"])
    team, ctx = Team(member, *workers(*names)), fresh(lead)
    await asyncio.gather(*(call_member(ctx, team, lead, name, "n") for name in names for _ in range(4)))
    assert seen == most


async def test_a_message_to_a_step_that_ended_is_not_taken() -> None:
    async def member(_: Member) -> dict[str, Any]:
        return {FINAL: {"kind": "report", "object": {"findings": ["x"]}}}

    lead = Orchestrator(name="lead", members=["sales"])
    team, ctx = Team(member, *workers("sales")), fresh(lead)
    book = ledger(ctx)
    book.plan = Plan(items=[], steps=[Step(id="s1", member="sales", need="n")])
    await plans.wait(ctx, book, team, lead, 5)
    order = plans.ManageWork(action="redirect", step_id="s1", text="only online")
    said = await plans._manage(order, ctx, book, team, lead, {"sales"}, 5)
    assert "has ended" in said
    assert not ctx.mailbox.unread()


async def test_a_batch_begun_again_is_not_counted_twice() -> None:
    async def member(_: Member) -> dict[str, Any]:
        return {FINAL: {"kind": "report", "object": {"about": "x"}, "flags": [], "figures": {}}}

    lead = Orchestrator(name="lead", members=["reader"])
    team, ctx = Team(member, *workers("reader")), fresh(lead)
    hold(ctx, {"rows": [{"n": str(n)} for n in range(5)]})
    asked = Phases.model_validate({"title": "x", "phases": [
        {"id": "read", "member": "reader", "each": "{p1.rows}", "need": "Read {item.n}.",
         "gives": [{"name": "about", "what": "topic"}]}]})
    rules = WorkflowSettings(pieces=6)
    first = Work(ctx, team, lead, asked, rules.pieces)
    assert _too_many(ctx, rules, first, {"read": 5}) is None
    await first.run()
    assert _too_many(ctx, rules, Work(ctx, team, lead, asked, rules.pieces), {"read": 5}) is None


def test_who_has_no_colleague_cant_hand_off() -> None:
    ctx = fresh()
    ctx.services["other_members"] = None
    assert "only one" in str(_no_hand_off("sales", ctx))
    ctx.services["other_members"] = {"sales": "sells"}
    assert _no_hand_off("sales", ctx) is None


def test_a_tool_that_acts_asks_first() -> None:
    def post(text: str) -> str:
        """Post it."""
        return text

    assert meta_of(with_meta(tool(post), kind="action")).approval == "required"
    assert meta_of(with_meta(tool(post), kind="rows")).approval == "none"


def test_a_router_beside_a_plan_is_named() -> None:
    lead = Orchestrator(name="lead", description="d", members=["clerk"], planning="always", router={"model": "main"})
    keystone = Keystone([*workers("clerk"), lead], models={"main": ScriptedChatModel()}, entry="lead")
    assert "agents.router_unused" in {p.code for p in keystone.problems()}
