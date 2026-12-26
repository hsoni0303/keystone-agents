"""Code looks whether what a standing agent needs is there, before a model works for nothing."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from keystone.agents import Keystone
from keystone.agents.unattended import Unattended, asked_alone, from_client
from keystone.core.principal import Principal
from keystone.core.results import utcnow
from keystone.core.specs import Worker
from keystone.core.standing import StandingError
from keystone.models.scripted import ScriptedChatModel
from keystone.standing import Clock, Ended, Standing

ANA = Principal(user_id="ana")
EVERY = {"kind": "schedule", "schedule": {"every": "day", "at": "08:00"}}
SHELVES = {"plans"}


def shelf() -> Any:
    async def look(person: Principal, what: str) -> str | None:
        if what == "broken":
            raise RuntimeError("the check itself")
        return None if what in SHELVES else f"there is no shelf '{what}'"

    return look


class Desk:
    def __init__(self) -> None:
        self.now, self.worked = datetime(2026, 6, 5, 7, tzinfo=UTC), 0
        keystone = Keystone([Worker(name="clerk", description="d")], models={"main": ScriptedChatModel()})
        self.standing = Standing(keystone, {"needs": {"shelf": {"impl": f"{__name__}:shelf"}}}, now=lambda: self.now)
        self.clock = Clock(self.standing, self)  # type: ignore[arg-type]

    async def work(self, run: Any, agent: Any, person: Any, *, again: bool) -> Ended:
        self.worked += 1
        return Ended("finished", {"text": "Done."}, None)

    async def goes(self, **after: float) -> None:
        self.now += timedelta(**after)
        await self.clock.tick()
        await self.clock.settle()

    async def made(self, *needs: str, **more: Any) -> str:
        return (await self.standing.create(ANA, {"name": "n", "goal": "g", "trigger": EVERY, "needs": list(needs),
                                                 **more})).id

    async def told(self) -> list[str]:
        return [n.text for n in await self.standing.news(ANA)]


async def test_the_person_is_told_once_and_it_works_again_when_the_thing_is_back() -> None:
    desk = Desk()
    id = await desk.made("shelf: maps")
    await desk.goes(days=1)
    await desk.goes(days=1)
    assert (desk.worked, len(told := await desk.told())) == (0, 1)
    assert "there is no shelf 'maps'" in told[0]
    assert [r.outcome for r in await desk.standing.runs(ANA, id)] == ["cancelled", "cancelled"]
    SHELVES.add("maps")
    await desk.goes(days=1)
    SHELVES.discard("maps")
    assert desk.worked == 1


async def test_it_can_be_left_out_silently() -> None:
    desk = Desk()
    await desk.made("shelf: maps", if_missing="skip")
    await desk.goes(days=1)
    assert (desk.worked, await desk.told()) == (0, [])


async def test_or_looked_for_again_three_times_a_quarter_of_an_hour_apart() -> None:
    desk = Desk()
    id = await desk.made("shelf: maps", if_missing="retry")
    await desk.goes(days=1)
    for _ in range(2):
        await desk.goes(minutes=16)
        assert await desk.told() == []
    await desk.goes(minutes=16)
    assert len(await desk.told()) == 1
    assert (await desk.standing.runs(ANA, id))[0].looked == 4
    assert desk.worked == 0


async def test_a_check_that_breaks_stops_no_work() -> None:
    desk = Desk()
    await desk.made("shelf: broken", "shelf: plans")
    await desk.goes(days=1)
    assert desk.worked == 1


async def test_a_page_that_does_not_answer_is_missing() -> None:
    desk = Desk()
    desk.standing.keystone.page_reader.transport = httpx.MockTransport(
        lambda request: httpx.Response(503 if request.url.path == "/hours" else 404))
    await desk.made("page: https://example.org/hours")
    await desk.goes(days=1)
    assert "answered 503" in (await desk.told())[0]


@pytest.mark.parametrize("need", ["moon: full", "shelf:", "shelf"])
async def test_what_nothing_here_can_look_for_is_refused(need: str) -> None:
    with pytest.raises(StandingError, match="nothing here can look for"):
        await Desk().made(need)


def test_a_client_cant_say_what_a_trigger_brought() -> None:
    run = Unattended(since=utcnow(), brought=[{"total": 5}], why="w")
    alone = asked_alone(from_client(run.as_props()))
    assert alone is not None
    assert (alone.brought, alone.why) == ([], "w")
