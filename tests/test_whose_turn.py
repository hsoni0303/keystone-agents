"""What comes first when several things wait: what a person asks, what happened, what a clock started, and what is
late."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from keystone.agents import Keystone
from keystone.core.principal import Principal
from keystone.core.specs import WorkerSpec
from keystone.core.standing import Cause
from keystone.models import queue
from keystone.models.queue import ModelQueue
from keystone.models.scripted import ScriptedChatModel
from keystone.server.config import Limits
from keystone.server.run import RunsFullError
from keystone.server.runs import RunRegistry
from keystone.standing import Clock, Ended, Standing
from keystone.standing.book import new_run
from keystone.storage import Change

ANA = Principal(user_id="ana")
FRIDAY = datetime(2026, 6, 5, 7, tzinfo=UTC)


def workdays(**more: Any) -> dict[str, Any]:
    return {"kind": "schedule", "schedule": {"every": "workday", "at": "08:30"}, **more}


class Desk:
    """Standing agents on a clock that a test moves."""

    def __init__(self, **config: Any) -> None:
        self.now = FRIDAY
        self.causes: list[Cause] = []
        self.worked = asyncio.Event()
        clerk = WorkerSpec.model_validate({"name": "clerk", "kind": "worker", "description": "d"})
        self.standing = Standing(Keystone([clerk], models={"main": ScriptedChatModel()}), config, now=lambda: self.now)
        self.clock = Clock(self.standing, self)  # type: ignore[arg-type]

    async def work(self, run: Any, agent: Any, person: Any, *, again: bool) -> Ended:
        self.causes.append(run.cause)
        self.worked.set()
        return Ended("finished", {"text": "Done."}, None)

    async def at(self, now: datetime) -> None:
        self.now = now
        await self.clock.tick()
        await self.clock.settle()


async def test_a_late_run_says_so_and_runs_once() -> None:
    desk = Desk()
    await desk.standing.create(ANA, {"name": "daily", "goal": "g", "trigger": workdays()})
    await desk.at(FRIDAY + timedelta(hours=1, minutes=31))
    assert "It was due" not in desk.causes[0].words
    await desk.at(datetime(2026, 6, 9, 7, tzinfo=UTC))
    assert len(desk.causes) == 2
    assert "It was due on 08 Jun 2026 08:30" in desk.causes[1].words


async def test_what_is_too_late_is_left_out_and_said() -> None:
    desk = Desk()
    await desk.standing.create(ANA, {"name": "daily", "goal": "g", "trigger": workdays(late="by_age")})
    at = (FRIDAY + timedelta(hours=1)).isoformat()
    await desk.standing.create(ANA, {"name": "call Ben", "goal": "g", "trigger": {"kind": "once", "at": at}})
    monday = datetime(2026, 6, 8, 7, tzinfo=UTC)
    await desk.at(monday)
    assert [c.kind for c in desk.causes] == ["once"], "a reminder is never left out"
    assert "It was due on 05 Jun 2026" in desk.causes[0].words
    assert [n.text for n in await desk.standing.news(ANA) if "left out" in n.text]
    await desk.at(monday + timedelta(hours=2))
    assert [c.kind for c in desk.causes] == ["once", "schedule"]


async def test_what_happened_goes_before_the_clock() -> None:
    desk = Desk(max_running=2)
    store = await desk.standing.store()
    for name, kind in (("one", "schedule"), ("two", "schedule"), ("three", "band")):
        agent = await desk.standing.create(ANA, {"name": name, "goal": "g", "trigger": workdays()})
        run = new_run(agent, Cause(kind=kind, words=name), desk.now)
        await store.change(agent.id, lambda a, _, run=run: Change(a, run))  # type: ignore[misc]
    first = await store.claim(desk.now, most=2)
    assert first is not None
    assert first[0].cause.words == "three"
    assert await store.claim(desk.now, most=2, mine=[first[0].id]) is None, "the last place is for what happens"
    second = await store.claim(desk.now, most=2)
    assert second is not None


async def test_an_event_is_looked_at_at_once() -> None:
    desk = Desk(look_seconds=30)
    await desk.standing.create(ANA, {"name": "daily", "goal": "g", "trigger": workdays()})
    watching = asyncio.create_task(desk.clock.watch())
    await asyncio.sleep(0.05)
    assert await desk.standing.wake(ANA, "band") == 0
    assert await desk.standing.wake(ANA, "schedule") == 1
    async with asyncio.timeout(2):
        await desk.worked.wait()
    watching.cancel()


async def order(model_queue: ModelQueue, *calls: tuple[str, Any]) -> list[str]:
    """In which order these calls go, once the one place is free."""
    went: list[str] = []

    async def go(name: str, person: str, priority: Any) -> None:
        async with model_queue.slot(person, priority):
            went.append(name)

    async with model_queue.slot("nobody"):
        waiting = [asyncio.create_task(go(f"{person} {priority}", person, priority)) for person, priority in calls]
        await asyncio.sleep(0.01)
    await asyncio.gather(*waiting)
    return went


async def test_a_question_goes_before_threads_and_background_work() -> None:
    assert await order(ModelQueue(1), ("ana", "background"), ("ana", "thread"), ("ana", "interactive")) == [
        "ana interactive", "ana thread", "ana background"]


async def test_threads_take_no_turn_from_what_a_person_asks() -> None:
    model_queue = ModelQueue(2)
    async with model_queue.slot("ana", "thread"):
        assert (await order(model_queue, ("ana", "interactive"), ("ben", "interactive")))[0] == "ana interactive"


async def test_nothing_waits_for_ever(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queue, "RISES_AFTER_S", 0.001)
    assert (await order(ModelQueue(1), ("ana", "background"), ("ben", "interactive")))[0] == "ana background"


async def test_places_are_kept_for_the_person() -> None:
    runs = RunRegistry(most_at_once=3, kept_for_person=2)
    done = asyncio.Event()

    async def works() -> Any:
        await done.wait()
        return
        yield

    await runs.start(("ana.t1", "1"), works(), by_agent=True)
    with pytest.raises(RunsFullError):
        await runs.start(("ana.t2", "2"), works(), by_agent=True)
    await runs.start(("ana.t3", "3"), works())
    await runs.start(("ana.t4", "4"), works())
    with pytest.raises(RunsFullError):
        await runs.start(("ana.t5", "5"), works())
    done.set()
    await runs.stop()
    with pytest.raises(ValidationError):
        Limits(runs_at_once=2, kept_for_person=2)
