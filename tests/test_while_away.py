"""Work that goes on while its person is away: it may ask them and waits, nobody is told what they do not read, and they
find what was done when they come back."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from ag_ui.core import RunAgentInput
from langchain_core.tools import tool

from keystone.agents import Keystone
from keystone.agents.approvals import Approvals
from keystone.agents.unattended import HeldBack, Unattended
from keystone.core.principal import Principal
from keystone.core.results import utcnow
from keystone.core.specs import Worker, WorkerSpec
from keystone.core.standing import StandingStateError
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app, standing
from keystone.server.config import ServerConfig
from keystone.standing import Clock, Ended, Standing
from keystone.testing.serving import running

ANA = Principal(user_id="ana")
START = datetime(2026, 6, 5, 7, tzinfo=UTC)
DAILY = {"kind": "schedule", "schedule": {"every": "day", "at": "08:30"}}


class Desk:
    """Standing agents on a clock that a test moves, whose runs end as the test says."""

    def __init__(self, *ends: str, **config: Any) -> None:
        self.now, self.ends, self.began = START, list(ends), 0
        clerk = WorkerSpec.model_validate({"name": "clerk", "kind": "worker", "description": "d"})
        self.standing = Standing(Keystone([clerk], models={"main": ScriptedChatModel()}), config, now=lambda: self.now)
        self.clock = Clock(self.standing, self)  # type: ignore[arg-type]

    async def work(self, run: Any, agent: Any, person: Any, *, again: bool) -> Ended:
        self.began += 1
        return Ended(self.ends.pop(0) if self.ends else "finished", {"text": "Done."}, None)  # type: ignore[arg-type]

    async def later(self, **by: float) -> None:
        self.now += timedelta(**by)
        await self.clock.tick()
        await self.clock.settle()

    async def made(self, **more: Any) -> Any:
        return await self.standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY, **more})

    async def run(self, agent: Any) -> Any:
        return (await self.standing.runs(ANA, agent.id))[0]

    async def kinds(self) -> list[str]:
        return [n.kind for n in reversed(await self.standing.news(ANA))]


async def test_a_run_that_asked_waits_and_ends_with_the_answer() -> None:
    desk = Desk("waiting", answer_hours=72)
    made = await desk.made(asks=True)
    await desk.later(hours=2)
    await desk.later(days=2)
    assert desk.began == 1
    run = await desk.run(made)
    assert run.asked_at is not None
    assert not run.working
    with pytest.raises(StandingStateError):
        await desk.standing.run_now(ANA, made.id)
    await desk.clock.answered(made, run, Ended("finished", {"text": "Sent."}, None, answered=True))
    run = await desk.run(made)
    assert (run.outcome, run.text, run.tries) == ("finished", "Sent.", 1)
    assert await desk.kinds() == ["question", "news"]
    await desk.later(days=1)
    assert desk.began == 2


async def test_nobody_answers_and_the_next_run_comes() -> None:
    desk = Desk("waiting", answer_hours=30)
    made = await desk.made(asks=True)
    await desk.later(hours=2)
    await desk.later(hours=31)
    run = (await desk.standing.runs(ANA, made.id))[-1]
    assert (run.outcome, run.tries) == ("waiting", 1)
    assert "30 hours" in str(run.error)
    await desk.later(days=1)
    assert desk.began == 2


async def test_one_that_may_not_ask_holds_nothing_up() -> None:
    desk = Desk("waiting")
    made = await desk.made()
    await desk.later(hours=2)
    assert (await desk.run(made)).outcome == "waiting"


async def test_what_nobody_reads_stops() -> None:
    desk = Desk(pause_unread=3, unread_days=1)
    made = await desk.made(tell="always")
    for _ in range(3):
        await desk.later(days=1)
    stopped = await desk.standing.get(ANA, made.id)
    assert stopped.paused is not None
    assert (stopped.state, stopped.paused.why, stopped.next_at) == ("paused", "unread", None)
    assert sorted(await desk.kinds()) == ["news", "news", "news", "paused"]


async def test_what_was_read_once_goes_on() -> None:
    desk = Desk(pause_unread=3, unread_days=1)
    made = await desk.made(tell="always")
    await desk.later(days=1)
    await desk.later(days=1)
    await desk.standing.seen(ANA)
    await desk.later(days=1)
    assert (await desk.standing.get(ANA, made.id)).state == "on"


@pytest.mark.parametrize(("asks", "held"), [(False, {"send", "file", "ask"}), (True, {"file"})])
def test_only_what_asks_first_is_offered(asks: bool, held: set[str]) -> None:
    def made(name: str, **meta: Any) -> Any:
        @tool(name)
        def one() -> str:
            """Do it."""
            return ""
        return with_meta(one, **meta)

    tools = [made("send", risk="write"), made("file"), made("ask", needs_person=True),
             made("read")]
    back = HeldBack([], ["file"])
    assert {t.name for t in tools if back._held(t.name, t, Unattended(since=utcnow(), asks=asks))} == held


def test_a_standing_yes_is_not_enough_with_nobody_there() -> None:
    keystone = Keystone([Worker(name="desk", description="d")], models={"main": ScriptedChatModel()})
    ctx = keystone.context(ANA)
    assert Approvals._settled(ctx)
    Unattended(since=utcnow(), asks=True).apply(ctx)
    assert not Approvals._settled(ctx)


@pytest.mark.parametrize("yes", [True, False])
async def test_a_job_asks_and_goes_on_with_the_answer(yes: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(standing, "LOOKS_AGAIN_S", 0.05)
    sent: list[str] = []

    @tool
    def send_letter(to: str) -> str:
        """Send a letter."""
        sent.append(to)
        return "sent"

    desk = Worker(name="desk", description="d", report="text", tools=[with_meta(send_letter, risk="write")])
    model = ScriptedChatModel(script=[call("send_letter", to="Ann"), "All is done."])
    keystone = Keystone([desk], models={"main": model})
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))

    async def until(holds: Any) -> Any:
        async with asyncio.timeout(10):
            while not (found := await holds()):  # noqa: ASYNC110 - it is asked over HTTP
                await asyncio.sleep(0.05)
        return found

    async with running(app) as url, httpx.AsyncClient(base_url=url, timeout=10) as http:
        made = (await http.post("/standing", json={"name": "Letters", "goal": "write", "trigger": DAILY,
                                                   "asks": True})).json()
        assert made["asks"]
        await http.post(f"/standing/{made['id']}/run")
        chat = made["thread_id"]

        async def run() -> Any:
            return (await http.get(f"/standing/{made['id']}/runs")).json()["runs"][0]

        async def asked() -> Any:
            await app.state.clock.tick()
            return (await run())["asked_at"]

        async def ended() -> Any:
            return (await run())["outcome"]

        await until(asked)
        assert sent == []
        away = (await http.get("/activity")).json()
        assert [w["id"] for w in away["waiting"]] == [chat]
        assert [c["standing"] for c in away["coming"]] == [made["id"]]
        waits = (await http.get(f"/threads/{chat}/messages")).json()["waiting"][0]
        decision = {"type": "approve"} if yes else {"type": "reject", "message": "no"}
        answer = RunAgentInput(thread_id=chat, run_id="answer", state={}, tools=[], context=[], messages=[],
                               forwarded_props={"command": {"resume": {"decisions": [decision]}}})
        assert waits["id"]
        reply = await http.post("/agents/desk", json=answer.model_dump(mode="json", by_alias=True),
                                headers={"accept": "text/event-stream"})
        assert "All is done." in reply.text
        assert await until(ended) == "finished"
        assert sent == (["Ann"] if yes else [])
        done = (await http.get("/activity")).json()["done"]
        assert [(d["title"], d["outcome"]) for d in done] == [("Letters", "finished")]
