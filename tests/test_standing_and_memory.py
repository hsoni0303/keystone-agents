"""Agents that work by themselves, what a person is told, and what is kept of them."""

import asyncio
import io
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import ToolMessage
from langgraph.store.memory import InMemoryStore

from keystone.agents import Keystone
from keystone.agents.library import _own_files
from keystone.core.events import Event
from keystone.core.finding import words_in
from keystone.core.holding import was_refused
from keystone.core.pack import calendar_of
from keystone.core.principal import Principal, thread_key
from keystone.core.run import RunContext
from keystone.core.specs import Worker, WorkerSpec
from keystone.memory import Memory, profile
from keystone.memory.config import MemoryConfig
from keystone.memory.learning import NewLine, ProfileChanges
from keystone.models.scripted import ScriptedChatModel, call
from keystone.observability.config import ObservabilityConfig
from keystone.observability.logs import Logs
from keystone.observability.masking import Masks
from keystone.server.paging import cursor
from keystone.server.told import told_stream
from keystone.standing import Clock, Ended, Standing
from keystone.standing.propose import moment_of
from keystone.storage.chats import Chat, ChatsHere, Exchange

ANA = Principal(user_id="ana")
DAILY = {"kind": "schedule", "schedule": {"every": "day", "at": "09:00"}}
START = datetime(2026, 6, 1, 8, tzinfo=UTC)


class Time:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def time() -> Time:
    return Time()


@pytest.fixture
def standing(time: Time) -> Standing:
    clerk = WorkerSpec.model_validate({"name": "clerk", "kind": "worker", "description": "d"})
    return Standing(Keystone([clerk], models={"main": ScriptedChatModel()}), now=time)


async def test_one_that_cant_go_on_holds_up_no_other(standing: Standing, time: Time) -> None:
    daily = await standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY})
    time.now += timedelta(seconds=1)
    at = (time.now + timedelta(hours=1)).isoformat()
    once = await standing.create(ANA, {"name": "once", "goal": "g", "trigger": {"kind": "once", "at": at}})
    await standing.pause_all(ANA)
    time.now += timedelta(hours=3)
    await standing.resume_all(ANA)
    assert (await standing.get(ANA, daily.id)).state == "on"
    late = await standing.get(ANA, once.id)
    assert late.state == "paused"
    assert late.trouble


async def test_a_paused_one_stays_paused_when_its_schedule_changes(standing: Standing) -> None:
    made = await standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY})
    await standing.pause(ANA, made.id)
    later = {"kind": "schedule", "schedule": {"every": "day", "at": "10:00"}}
    changed = await standing.edit(ANA, made.id, {"trigger": later})
    assert (changed.state, changed.next_at) == ("paused", None)
    resumed = await standing.resume(ANA, made.id)
    assert resumed.next_at is not None
    assert resumed.next_at.hour == 10


async def test_one_paused_until_a_day_goes_on_by_itself(standing: Standing, time: Time) -> None:
    worked = []

    class Runner:
        async def work(self, run: Any, agent: Any, person: Any, *, again: Any) -> Ended:
            worked.append(time.now)
            return Ended("done", {}, None)

    clock = Clock(standing, Runner())  # type: ignore[arg-type]
    made = await standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY})
    paused = await standing.pause(ANA, made.id, until=datetime(2026, 6, 4, tzinfo=UTC))
    assert (paused.state, paused.next_at) == ("paused", datetime(2026, 6, 4, 9, tzinfo=UTC))
    later = {"kind": "schedule", "schedule": {"every": "day", "at": "10:00"}}
    assert (await standing.edit(ANA, made.id, {"trigger": later})).next_at == datetime(2026, 6, 4, 10, tzinfo=UTC)
    for _ in range(5):
        time.now += timedelta(hours=26)
        await clock.tick()
        await clock.settle()
    assert [day.day for day in worked] == [4, 5, 6]
    assert (await standing.get(ANA, made.id)).state == "on"


async def test_a_paused_one_does_not_try_again(standing: Standing, time: Time) -> None:
    worked = []

    class Runner:
        async def work(self, run: Any, agent: Any, person: Any, *, again: Any) -> Ended:
            worked.append(run.id)
            await standing.pause(ANA, agent.id)
            return Ended("failed", {}, None, error="boom")

    clock = Clock(standing, Runner())  # type: ignore[arg-type]
    made = await standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY})
    time.now += timedelta(days=1)
    for _ in range(3):
        await clock.tick()
        await clock.settle()
        time.now += timedelta(minutes=30)
    assert len(worked) == 1
    assert [run.outcome for run in await standing.runs(ANA, made.id)] == ["failed"]


@pytest.mark.parametrize(("now", "words", "hours"), [
    (datetime(2026, 10, 25, 0, 30, tzinfo=UTC), "in 2 hours", 2),
    (datetime(2026, 3, 29, 0, 30, tzinfo=UTC), "in 1 hour", 1),
])
def test_an_hour_is_an_hour_when_clocks_change(now: datetime, words: str, hours: int) -> None:
    found = moment_of(words, [], now.astimezone(ZoneInfo("Europe/London")), calendar_of(None))
    assert found.astimezone(UTC) - now == timedelta(hours=hours)


async def test_all_that_was_missed_is_told() -> None:
    news = [SimpleNamespace(id=f"{i:03}", at=START + timedelta(minutes=i)) for i in range(131)]

    async def read(limit: int = 50, after: tuple[datetime, str] | None = None) -> list[Any]:
        return [n for n in reversed(news) if after is None or (n.at, n.id) < after][:limit]

    async def told(found: list[Any]) -> list[Event]:
        return [Event(type="standing.told", data={"id": n.id}, at=n.at) for n in found]

    runs = SimpleNamespace(stopping=False)
    request: Any = SimpleNamespace(headers={"last-event-id": cursor(START, "000")},
                                   app=SimpleNamespace(state=SimpleNamespace(runs=runs)))
    got = []
    async for line in told_stream(request, None, read, told, lambda: START).body_iterator:
        got += [line] if str(line).startswith("id:") else []
        if len(got) == 130:
            break
    assert '"001"' in str(got[0])
    assert '"130"' in str(got[-1])


async def test_search_finds_a_changed_question_as_it_is_now() -> None:
    store, owner = ChatsHere(), "a" * 32
    thread = f"{owner}.t1"
    await store.open(Chat(thread, owner, "t1", "x", "hello"), None)
    await store.say(thread, [Exchange("m0", "opening hours", "nine", START),
                             Exchange("m1", "loans harbour", "twelve", START + timedelta(minutes=1)),
                             Exchange("m2", "follow roses", "yes", START + timedelta(minutes=2))])
    await store.say(thread, [Exchange("m1", "members station", "forty", START + timedelta(minutes=1))])

    async def found(word: str) -> int:
        return len(await store.search(owner, words_in(word), 5))

    assert [await found(w) for w in ("hours", "station", "harbour", "roses")] == [1, 1, 0, 0]


@pytest.mark.parametrize("deleted", ["memory", "chat"])
async def test_what_was_deleted_is_not_learned_after_all(monkeypatch: pytest.MonkeyPatch, deleted: str) -> None:
    store = InMemoryStore()

    async def turns(_: str) -> list[Any]:
        return []

    memory = Memory(MemoryConfig(), None, store=lambda: store, turns=turns)  # type: ignore[arg-type]
    thread, shelf = thread_key(ANA, "t"), memory.shelf(ANA, "profile")
    await shelf.beside("asked").put("t#1", {"thread": thread, "question": "I run the harbour branch, what is late?",
                                            "at": START.isoformat()})
    asked, go_on = asyncio.Event(), asyncio.Event()

    async def written(*_: Any, **__: Any) -> ProfileChanges:
        asked.set()
        await go_on.wait()
        return ProfileChanges(add=[NewLine(part="person", text="Runs the harbour branch", questions=[1],
                                           said="I run the harbour branch")])

    monkeypatch.setattr(profile, "written", written)
    learning = asyncio.create_task(memory.kinds["profile"].learn(shelf, ANA))  # type: ignore[attr-defined]
    await asked.wait()
    await (memory.clear(ANA) if deleted == "memory" else memory.forget_chat(thread))
    go_on.set()
    await learning
    assert await memory.items(ANA) == []
    assert await shelf.beside("asked").all() == {}


@pytest.mark.parametrize("client", ["anthropic", "openai"])
def test_a_model_client_does_not_log_the_question(client: str) -> None:
    logs, out = Logs(ObservabilityConfig(logs={"level": "debug"}), Masks([]), Path()), io.StringIO()  # type: ignore[arg-type]
    logs.handler.setStream(out)  # type: ignore[attr-defined]
    try:
        logging.getLogger(f"{client}._base_client").debug("Request options: %s", {"content": "a private question"})
        logging.getLogger(f"{client}._base_client").warning("retrying")
    finally:
        logs.leave()
    assert "private" not in out.getvalue()
    assert "retrying" in out.getvalue()


def test_files_of_two_workspaces_are_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    def files(**who: Any) -> tuple[str, ...]:
        monkeypatch.setattr("keystone.agents.library.current", lambda _: RunContext(principal=Principal(**who)))
        return _own_files(SimpleNamespace())  # type: ignore[arg-type]

    assert files(user_id="ana") == ("files", "ana")
    assert len({files(user_id="ana"), files(user_id="ana", workspace="b"), files(user_id="ana~~b")}) == 3




async def test_a_failed_look_comes_again_soon(standing: Standing, time: Time, monkeypatch: pytest.MonkeyPatch) -> None:
    made = await standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY})
    clock, waits = Clock(standing), []

    async def broken(*_: Any) -> Any:
        raise RuntimeError("the source is restarting")

    monkeypatch.setattr(standing, "look", broken)
    time.now += timedelta(hours=1)
    for _ in range(4):
        await clock.tick()
        again = (await standing.get(ANA, made.id)).next_at
        assert again is not None
        waits.append(again - time.now)
        time.now = again
    assert waits[:3] == [timedelta(minutes=m) for m in (1, 5, 10)]
    assert waits[3] > timedelta(hours=20)


@pytest.mark.parametrize(("answer", "kept"), [("Remember it", 1), ("Not now", 0), ("How many books are there?", 0)])
async def test_what_is_not_kept_is_a_refusal(answer: str, kept: int) -> None:
    model = ScriptedChatModel(script=[call("remember", line="I work on Saturdays"), "Fine."])
    spec = Worker(name="desk", description="d", report="text", memory=["profile"])
    keystone = Keystone([spec], models={"main": model}, memory={"profile": {"learn": False}})
    waits = await keystone.ask("Remember that I work on Saturdays", user=ANA, thread_id="t")
    assert waits.waiting
    await keystone.resume(answer, user=ANA, thread_id="t")
    told = [m for m in model.seen[-1] if isinstance(m, ToolMessage)][-1]
    assert was_refused(told) is not bool(kept)
    assert ("newest message" in str(told.text)) is answer.endswith("?")
