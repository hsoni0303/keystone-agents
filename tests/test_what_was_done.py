"""What agents did for a person, told from what is kept anyway, and work that nobody reads."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from langgraph.store.memory import InMemoryStore

from keystone.agents import Keystone
from keystone.channels import Channels
from keystone.core.principal import Principal, thread_key
from keystone.core.specs import Worker
from keystone.core.standing import Cause, StandingAgent
from keystone.models.scripted import ScriptedChatModel
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.standing import Clock, Ended, Standing
from keystone.standing.book import new_run
from keystone.storage import Change
from keystone.storage.channels import Placed
from keystone.storage.chats import Chat
from keystone.testing.serving import running

DAILY = {"kind": "schedule", "schedule": {"every": "day", "at": "08:30"}}
START = datetime(2026, 6, 5, 7, tzinfo=UTC)


class Place:
    """A server with standing agents whose runs a test writes down itself."""

    def __init__(self, **config: Any) -> None:
        self.now = START
        self.keystone = Keystone([Worker(name="clerk", description="d")], models={"main": ScriptedChatModel()},
                                 memory={"notebook": {}}, store=InMemoryStore())
        Channels(self.keystone, {})
        self.standing = Standing(self.keystone, config, now=lambda: self.now)
        self.app = create_app(self.keystone, ServerConfig.model_validate({"title_model": "off"}))
        self.person = Principal(user_id="ana")

    async def made(self, name: str = "daily", **more: Any) -> StandingAgent:
        return await self.standing.create(self.person, {"name": name, "goal": "g", "trigger": DAILY, **more})

    async def ran(self, agent: StandingAgent, day: float, *, told: bool, why: str = "It is due.") -> None:
        at = START + timedelta(days=day)
        run = new_run(agent, Cause(kind="schedule", words=why), at).model_copy(update={
            "started_at": at, "ended_at": at, "outcome": "finished", "told": told})
        await (await self.standing.store()).change(agent.id, lambda a, _: Change(a, run))


async def did(http: httpx.AsyncClient, **params: Any) -> tuple[list[dict[str, Any]], str | None]:
    found = (await http.get("/did", params=params)).raise_for_status().json()
    return found["did"], found["next"]


async def test_one_list_with_quiet_looks_as_one_line_and_no_entry_lost_between_pages() -> None:
    place = Place()
    daily, other = await place.made(), await place.made("other")
    for day in range(1, 7):
        await place.ran(daily, day, told=day == 6)
    await place.ran(other, 2.5, told=True, why="The list has a new entry.")
    shelf = place.keystone.memory.shelf(place.person, "profile")
    kind: Any = place.keystone.memory.kind("profile")
    await kind.save(shelf, "Looks after the garden")
    async with running(place.app) as url, httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ana"}) as http:
        found, end = await did(http)
        assert end is None
        assert [(e["kind"], e.get("quiet")) for e in found] == [
            ("remembered", None), ("run", 0), ("run", 3), ("run", 0), ("run", 2)]
        quiet = [e["words"] for e in found if e.get("quiet", 0) > 1]
        assert "3 times" in quiet[0]
        assert next(e for e in found if e["title"] == "other")["because"] == "The list has a new entry."
        seen, after, pages = 0, None, 0
        while pages == 0 or after:
            page, after = await did(http, limit=2, **({"after": after} if after else {}))
            seen += sum(e.get("quiet") or 1 for e in page)
            pages += 1
        assert seen == 8
        only, _ = await did(http, kinds="remembered")
        assert [e["title"] for e in only] == ["Looks after the garden"]
    async with running(place.app) as url, httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ben"}) as http:
        assert await did(http) == ([], None)


async def test_a_chat_that_was_asked_in_private_never_appears() -> None:
    place = Place()
    chats, store = place.app.state.chats, await place.keystone.services["channels"].store()
    for name in ("open", "private"):
        thread, asked = thread_key(place.person, name), thread_key(place.person, f"from-{name}")
        await chats.store.open(Chat(thread=thread, owner=place.person.hashed_id(), id=name, agent="clerk",
                                    title=name), None)
        await store.open(Placed(thread=thread, owner=place.person.hashed_id(), by_agent=True, asked_in=asked,
                                said=("Look at the roses",)))
    await place.keystone.memory.note(place.keystone.context(
        place.person, thread_id=thread_key(place.person, "from-private"), incognito=True))
    async with running(place.app) as url, httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ana"}) as http:
        found, _ = await did(http)
    assert [(e["title"], e["because"]) for e in found] == [("open", "Look at the roses")]


class Reader:
    """Runs that always have something to tell."""

    async def work(self, run: Any, agent: Any, person: Any, *, again: bool) -> Ended:
        return Ended("finished", {"text": "Done."}, None)


async def after_days(place: Place, days: int, **more: Any) -> StandingAgent:
    clock = Clock(place.standing, Reader())  # type: ignore[arg-type]
    made = await place.made(tell="always", **more)
    for _ in range(days):
        place.now += timedelta(days=1)
        await clock.tick()
        await clock.settle()
    return await place.standing.get(place.person, made.id)


async def test_what_nobody_reads_stops_after_enough_days_and_not_where_they_want_it_kept() -> None:
    assert (await after_days(Place(pause_unread=3), 5)).state == "on"
    assert (await after_days(Place(pause_unread=9), 7)).state == "on"
    assert (await after_days(Place(pause_unread=3), 6)).state == "paused"
    assert (await after_days(Place(pause_unread=3), 9, keep=True)).state == "on"


async def test_all_that_one_told_is_marked_as_read() -> None:
    place = Place()
    first = await after_days(place, 2)
    await after_days(place, 1)
    async with running(place.app) as url, httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ana"}) as http:
        assert (await http.post(f"/standing/{first.id}/seen")).json()["seen"] == 3
        assert len((await http.get("/standing/news?unseen=true")).json()["news"]) == 1
