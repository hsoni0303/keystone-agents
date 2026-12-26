"""Agents that people make: what they may do never grows, all of it is made with one yes and goes with one delete."""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from ag_ui.core import RunAgentInput, UserMessage
from pydantic import Field

from keystone.agents import Keystone
from keystone.binders import Binders
from keystone.channels import Channels
from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal, thread_key
from keystone.core.project import Project, ProjectConfig
from keystone.core.specs import MemberRef, Orchestrator, Worker
from keystone.core.standing import StandingError
from keystone.core.tooling import ToolMeta
from keystone.memory.config import MemoryConfig
from keystone.models.scripted import ScriptedChatModel, call
from keystone.own_agents import OwnAgentError, OwnAgents, OwnAgentsConfig, OwnDraft, own_agent_problems
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.standing import Standing, Updates
from keystone.testing.serving import running
from keystone.tools import tool
from keystone.tools.config import FetchConfig
from keystone.tools.pages import PageReader

ANA, BEN = Principal(user_id="ana"), Principal(user_id="ben")
DONE: list[str] = []


@pytest.fixture(autouse=True)
def _files_go_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


@tool
def find_books(topic: str) -> str:
    """Look for books on a topic. It knows them all."""
    DONE.append(topic)
    return "Roses and more."


@tool(meta=ToolMeta(kind="action", risk="write"))
def order_book(title: str) -> str:
    """Order a book."""
    DONE.append(f"ordered {title}")
    return "ordered"


class Notes(ScriptedChatModel):
    """Remembers what tools it was offered."""

    tools: list[set[str]] = Field(default_factory=list)

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedChatModel:
        self.tools.append({getattr(t, "name", "") for t in tools})
        return self


class Town:
    async def read(self, person: Principal, names: list[str]) -> Updates:
        if "Nowhere" in names:
            raise StandingError("there is no place 'Nowhere'")
        return Updates(items=[], again=timedelta(minutes=30))


def library(*script: Any, **config: Any) -> tuple[Keystone, OwnAgents, Notes]:
    DONE.clear()
    model = Notes(script=list(script))
    keystone = Keystone([
        Worker(name="desk", description="d", report="text", labels={"name": "Desk"}, ask_user=True,
               tools=["find_books", "order_book", "make_agent", "change_agent", "propose_standing_agent",
                      "open_thread", "read_attachment"], directs=["cataloguer", "own"]),
        Worker(name="cataloguer", description="Sorts books.", labels={"name": "Cataloguer"}, report="text",
               for_person="Speak warmly.", for_lead="Be brief."),
    ], models={"main": model}, tools={t.name: t for t in (find_books, order_book)}, entry=["desk"],
        memory=MemoryConfig.model_validate({"notebook": {}, "profile": {"learn": False}}))
    Channels(keystone, {})
    Standing(keystone, {"try_run": True, "agents": ["desk"], "feeds": {"town": {"impl": f"{__name__}:Town"}}})
    return keystone, OwnAgents(keystone, {"entry": "desk", **config}), model


READER = OwnDraft(name="Rose reader", does="Reads about roses", instructions="Only red ones", tools=["find_books"])


@asynccontextmanager
async def served(keystone: Keystone, user: str = "ana") -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    async with running(app) as url, httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": user}) as http:
        yield http


def offered(model: ScriptedChatModel, n: int = -1) -> str:
    return "\n".join(str(m.text) for m in model.seen[n])


async def test_a_tool_it_was_not_given_is_neither_offered_nor_done() -> None:
    keystone, own, model = library(call("order_book", title="Roses"), call("find_books", topic="roses"), "Here.")
    made = await own.make(ANA, READER)
    await own.belongs(ANA, "t", made.id)
    assert (await keystone.ask("Order it", user=ANA, thread_id=thread_key(ANA, "t"))).text == "Here."
    assert DONE == ["roses"]
    assert "find_books" in model.tools[0]
    assert not model.tools[0] & {"order_book", "make_agent", "open_thread"}
    assert "Only red ones" in offered(model, 0)
    assert "“Rose reader”" in offered(model, 0)
    await keystone.close()


async def test_one_more_than_allowed_and_a_wrong_tool_are_refused_before_the_question() -> None:
    draft = {"name": "Second", "does": "Reads", "tools": ["find_books"]}
    keystone, own, _ = library(call("make_agent", **draft), "No room.", call("make_agent", **draft | {
        "tools": ["fly"]}), "No such tool.", most=1)
    made = await own.make(ANA, READER)
    first = await keystone.ask("Make one that reads", user=ANA)
    assert not first.is_waiting
    await own.delete(ANA, made.id)
    second = await keystone.ask("Make one that flies", user=ANA)
    assert not second.is_waiting
    assert await own.all(ANA) == []
    await keystone.close()


async def test_it_is_made_with_what_it_follows_after_one_yes() -> None:
    keystone, own, _ = library(call("make_agent", name="Harbour watch", does="Tells what is new at the harbour",
                                    tools=["find_books"], follow=["Harbour"]), "It is there.")
    asked = await keystone.ask("Keep track of the Harbour and tell me at any update", user=ANA, thread_id="c")
    assert asked.is_waiting
    assert "find_books" in str(asked.interrupts)
    assert "Harbour" in str(asked.interrupts)
    assert await own.all(ANA) == []
    done = await keystone.resume("Yes", thread_id="c", user=ANA)
    assert not done.is_waiting
    [made] = await own.all(ANA)
    [job] = await own.jobs(ANA, made.id)
    assert (job.kind, job.state, job.trigger["names"]) == ("updates", "on", ["Harbour"])
    assert await own.all(BEN) == []
    await keystone.close()


@pytest.mark.parametrize(("make", "by_itself", "waits", "there"), [
    ("allow", False, False, 1), ("allow", True, True, 0), ("ask", False, True, 0), ("never", False, False, 0)])
async def test_an_agent_makes_one_at_once_where_the_project_allows_it(
        make: str, by_itself: bool, waits: bool, there: int) -> None:
    times = {"every": "week", "on": ["monday"], "task": "Read"} if by_itself else {}
    keystone, own, _ = library(call("make_agent", name="Reader", does="Reads", tools=["find_books"], **times),
                               "As you say.", make=make)
    assert (await keystone.ask("Read up on roses", user=ANA)).is_waiting is waits
    assert len(await own.all(ANA)) == there
    await keystone.close()


async def test_a_day_is_added_to_its_set_times_and_the_rest_stays() -> None:
    keystone, own, _ = library(call("make_agent", name="Late books", does="Lists late books", tools=["find_books"],
                                    task="Which are late at 9?", every="week", on=["monday"], at=["09:00"]), "Made.",
                               call("change_agent", name="Late books"), call(
                                   "change_agent", name="Late books", on=["monday", "thursday"]), "Changed.")
    assert (await keystone.ask("List late books every Monday at 9", user=ANA, thread_id="c")).is_waiting
    await keystone.resume("Yes", thread_id="c", user=ANA)
    assert (await keystone.ask("On Thursdays too", user=ANA, thread_id="d")).is_waiting
    await keystone.resume("Yes", thread_id="d", user=ANA)
    [job] = await own.jobs(ANA)
    schedule = job.trigger["schedule"]
    assert (schedule["on"], schedule["at"], job.tell) == (["monday", "thursday"], ["09:00:00"], "always")
    assert job.goal == "Which are late at 9?"
    await keystone.close()


async def test_what_can_not_be_followed_makes_nothing() -> None:
    keystone, own, _ = library(call("make_agent", name="Watch", does="Tells", tools=[], follow=["Nowhere"]), "No.")
    assert not (await keystone.ask("Follow Nowhere", user=ANA)).is_waiting
    assert await own.all(ANA) == []
    await keystone.close()


async def test_a_figure_the_model_made_up_gets_into_no_instructions() -> None:
    keystone, own, _ = library(call("make_agent", name="Watch", does="Tells", tools=[],
                                    instructions="Only over 350 pages"), "No.")
    assert not (await keystone.ask("Make a reader of long books", user=ANA)).is_waiting
    assert await own.all(ANA) == []
    await keystone.close()


async def test_deleting_takes_jobs_files_and_memory_and_leaves_a_chat_that_says_so() -> None:
    keystone, own, _ = library(call("note_down", text="They like old roses"), "Fine.")
    goes_on = {"goal": "What is new?", "trigger": {"kind": "updates", "names": ["Harbour"]}}
    async with served(keystone) as http:
        body = READER.model_dump() | {"jobs": [goes_on]}
        made = (await http.post("/own-agents", json=body)).json()
        assert (made["state"], len(made["jobs"])) == ("on", 1)
        id_, chat = made["id"], made["jobs"][0]["thread_id"]
        await http.post(f"/own-agents/{id_}/files", params={"name": "list.txt"}, content=b"roses")
        assert len((await http.get(f"/own-agents/{id_}/files")).json()) == 1
        assert (await http.put("/threads/t/own-agent", json={"agent": id_})).json()["entry"] == "desk"
        await keystone.ask("Hello", user=ANA, thread_id=thread_key(ANA, "t"))
        assert len(await keystone.memory.within(f"own-{id_}").items(ANA, "notebook")) == 1
        assert (await http.delete(f"/own-agents/{id_}")).json() == {"deleted": True}
        assert (await http.get("/standing")).json()["standing"] == []
        assert own.files.list(own.key(ANA, id_)) == []
        assert await keystone.memory.within(f"own-{id_}").items(ANA) == []
        for thread in ("t", chat):
            assert (await http.get(f"/threads/{thread}/own-agent")).json()["gone"] is True
        with pytest.raises(OwnAgentError, match="was deleted"):
            await keystone.ask("Still there?", user=ANA, thread_id=thread_key(ANA, "t"))


async def test_nobody_reaches_another_persons_agent_and_a_chat_stays_with_one() -> None:
    keystone, own, _ = library()
    made = await own.make(ANA, READER)
    other = await own.make(ANA, READER.model_copy(update={"name": "Other"}))
    async with served(keystone, "ben") as http:
        assert (await http.get(f"/own-agents/{made.id}")).status_code == 404
        assert (await http.put("/threads/t/own-agent", json={"agent": made.id})).status_code == 404
        assert (await http.get("/own-agents")).json()["agents"] == []
    await own.belongs(ANA, "t", made.id)
    with pytest.raises(OwnAgentError, match="another agent"):
        await own.belongs(ANA, "t", other.id)


async def test_a_chat_opened_from_one_of_theirs_and_a_job_proposed_there_are_its_own() -> None:
    keystone, own, _ = library()
    made = await own.make(ANA, READER)
    await own.belongs(ANA, "t", made.id)
    here = thread_key(ANA, "t")
    await own.follow(thread_key(ANA, "new"), here)
    standing: Standing = keystone.services["standing"]
    standing.on_proposed.append(own.proposed)
    job = await standing.propose(ANA, {"name": "n", "goal": "g", "entry": "desk", "trigger": {
        "kind": "updates", "names": ["Harbour"]}}, asked_in=here)
    assert await own.whose(ANA, ["new", job.chat]) == {"new": made.id, job.chat: made.id}
    assert [j.id for j in await own.jobs(ANA, made.id)] == [job.id]


async def test_a_draft_is_tried_out_and_nothing_is_kept() -> None:
    keystone, own, _ = library(call("find_books", topic="roses"), "Red ones.")
    async with served(keystone) as http:
        tried = (await http.post("/own-agents/try", json=READER.model_dump() | {"question": "Which?"})).json()
        assert tried["text"] == "Red ones."
        there = {c["id"]: c.get("parts") for c in (await http.get("/capabilities")).json()}
        assert (there["standing"], there["own_agents"]) == (["try", "updates"], [])
        about = (await http.get("/own-agents/about")).json()
        assert {t["name"] for t in about["tools"]} == {"find_books", "order_book", "propose_standing_agent",
                                                       "open_thread"}
        when = (await http.post("/own-agents/when", json={"trigger": {
            "kind": "schedule", "schedule": {"every": "day", "at": ["08:00"], "timezone": "UTC"}}})).json()
        assert when["runs"]
        assert when["next_at"]
    assert await own.all(ANA) == []


async def test_its_memory_is_its_own_beside_that_of_binders() -> None:
    keystone, own, model = library(call("note_down", text="They like old roses"), "One.", *["Well."] * 6)
    Binders(keystone, {})
    made = await own.make(ANA, READER)
    await own.belongs(ANA, "t", made.id)
    await own.belongs(ANA, "t2", made.id)
    for chat in ("t", "t2", "elsewhere"):
        await keystone.ask("Hello", user=ANA, thread_id=thread_key(ANA, chat))
    asked = [offered(model, n) for n in range(len(model.seen)) if "Today is" in offered(model, n)]
    assert ["like old roses" in text for text in asked[-2:]] == [True, False]
    await keystone.close()


async def test_what_one_noted_is_listed_as_its_own_and_as_no_binders() -> None:
    keystone, own, _ = library(call("note_down", text="Leave out reprints"), "Noted.")
    made = await own.make(ANA, READER)
    async with served(keystone) as http:
        await own.belongs(ANA, "t", made.id)
        await keystone.ask("Leave out reprints from now on", user=ANA, thread_id=thread_key(ANA, "t"))
        [line] = (await http.get("/did", params={"kinds": "remembered"})).json()["did"]
    assert (line["own_agent"], line["binder"]) == (made.id, None)


async def test_a_person_does_without_one_of_the_team_and_has_it_back() -> None:
    keystone, own, model = library("Fine.", "Hello.", "Sorted.", team=True)
    async with served(keystone) as http:
        assert [(a["id"], a["removed"]) for a in (await http.delete("/team/cataloguer")).json()] == [
            ("cataloguer", True)]
        await keystone.ask("Hello", user=ANA)
        assert "removed these from their team: Cataloguer" in offered(model)
        with pytest.raises(OwnAgentError, match="you removed"):
            await keystone.ask("Sort", user=ANA, agent="cataloguer")
        await keystone.ask("Hello", user=BEN)
        assert "removed these" not in offered(model)
        await http.put("/team/cataloguer")
        assert (await keystone.ask("Sort", user=ANA, agent="cataloguer")).text == "Sorted."
        assert (await http.delete("/team/desk")).status_code == 404
    assert await own.removed(ANA) == set()


async def test_an_agent_named_in_the_question_is_pointed_out() -> None:
    keystone, own, model = library("a.", "b.", "c.")
    await own.make(ANA, READER)
    for question in ("Let the Cataloguer look at it", "Ask my rose reader", "Is there a catalogue?"):
        await keystone.ask(question, user=ANA)
    said = ["The person names" in offered(model, n) for n in range(3)]
    assert said == [True, True, False]
    await keystone.close()


async def test_an_agent_speaks_to_a_person_otherwise_than_to_its_lead() -> None:
    model = ScriptedChatModel(script=["Hello.", call("delegate", member="cataloguer", need="Sort"), "Sorted.",
                                      "All done."])
    keystone = Keystone([
        Orchestrator(name="desk", description="d", answer="text", members=[MemberRef(agent="cataloguer")]),
        Worker(name="cataloguer", description="Sorts.", report="text", for_person="Speak warmly.",
               for_lead="Be brief."),
    ], models={"main": model})
    await keystone.ask("Hello", user=ANA, agent="cataloguer")
    assert "Speak warmly." in offered(model)
    assert "Be brief." not in offered(model)
    await keystone.ask("Sort them", user=ANA, agent="desk")
    asked = [offered(model, n) for n in range(1, len(model.seen))]
    assert any("Be brief." in text for text in asked)
    assert not any("Speak warmly." in text for text in asked)
    await keystone.close()


async def test_what_middleware_brings_is_not_there_either(tmp_path: Path) -> None:
    front = Notes(script=[call("hand_on", to="clerk"), call("write_file", file_path="/x.txt", content="x"), "Here."])
    desk = Worker(name="desk", description="d", report="text", hands_on_to=["clerk"],
                  filesystem={"backend": "folder", "path": str(tmp_path)})  # type: ignore[arg-type]
    keystone = Keystone([desk, Worker(name="clerk", description="c", report="text")], models={"main": front},
                        entry=["desk", "clerk"])
    Channels(keystone, {})
    Standing(keystone, {"agents": ["desk"]})
    own = OwnAgents(keystone, {"entry": "desk"})
    assert set(own.choices()) == {"files"}
    async with served(keystone) as http:
        for id, tools in (("a", []), ("b", ["files"])):
            made = await own.make(ANA, OwnDraft(name=id, does="x", tools=tools))
            await http.put(f"/threads/{id}/own-agent", json={"agent": made.id})
        assert (await keystone.ask("Go", user=ANA, thread_id=thread_key(ANA, "a"))).text == "Here."
        assert not os.listdir(tmp_path)
        assert not front.tools[0] & {"hand_on", "write_file", "read_file", "ls"}
        front.script.append("Here.")
        await keystone.ask("Go", user=ANA, thread_id=thread_key(ANA, "b"))
        assert {"write_file", "read_file"} <= front.tools[-1]
        assert "hand_on" not in front.tools[-1]


async def test_a_try_says_what_the_draft_would_change() -> None:
    keystone, own, model = library(call("order_book", title="Roses"), "Ordered.")
    tried = await own.try_out(ANA, OwnDraft(name="R", does="x", tools=["order_book"]), "Order it")
    assert ([w.tool for w in tried.would], DONE) == (["order_book"], [])
    assert "the person is not there" not in offered(model)
    await keystone.close()


async def test_a_person_tries_one_thing_at_a_time() -> None:
    keystone, own, _ = library("Here.", "There.")
    tries = await asyncio.gather(*(own.try_out(ANA, READER, "Which?") for _ in range(4)), return_exceptions=True)
    assert sum(isinstance(t, KeystoneError) for t in tries) == 3
    assert (await own.try_out(ANA, READER, "Which?")).text == "There."
    await keystone.close()


async def test_ready_ones_are_offered_as_the_project_wrote_them() -> None:
    ready = {"name": "Rose news", "does": "Looks for new roses", "tools": ["find_books"],
             "when": {"every": "week", "on": "monday", "at": "08:00"}}
    keystone, own, _ = library(ready=[ready])
    async with served(keystone) as http:
        [offered] = (await http.get("/own-agents/about")).json()["ready"]
        assert offered == ready | {"when": {"every": "week", "on": ["monday"], "at": ["08:00:00"]}}, "no zone of ours"
        made = await http.post("/own-agents", json={k: offered[k] for k in ("name", "does", "tools")} | {"jobs": [
            {"goal": "g", "trigger": {"kind": "schedule", "schedule": offered["when"]}}]})
        assert made.status_code == 201
    assert [a.name for a in await own.all(ANA)] == ["Rose news"]


def test_a_ready_one_with_a_tool_that_is_not_there_is_found_before_anybody_starts_from_it() -> None:
    keystone, _, _ = library()
    config = OwnAgentsConfig.model_validate({"entry": "desk", "ready": [
        {"name": "Rose news", "does": "d", "tools": ["find_books", "find_flowers"], "depth": "endless"}]})
    keystone.project = Project(Path(), ProjectConfig(), {}, {"own_agents": config}, None)
    found = own_agent_problems(keystone)
    assert [("find_flowers" in p.message, "endless" in p.message) for p in found] == [(True, False), (False, True)]


async def _until(found: Callable[[], Awaitable[Any]]) -> Any:
    for _ in range(200):
        if there := await found():
            return there
        await asyncio.sleep(0.05)
    raise AssertionError("it never came")


def plays(**lines: list[Any]) -> list[Any]:
    """Who works at the same time takes their lines by what they were asked, whoever comes first."""
    def step(messages: list[Any]) -> Any:
        asked = next(m.text for m in reversed(messages) if m.type == "human" and m.name != "keystone")
        return next(steps for words, steps in lines.items() if words in asked).pop(0)

    return [step] * 20


def team(*script: Any, **config: Any) -> tuple[Keystone, OwnAgents, Notes]:
    """An assistant that writes to the agents of its person, and they to it."""
    model = Notes(script=list(script))
    keystone = Keystone([Worker(name="desk", description="d", report="text", labels={"name": "Desk"}, role="assistant",
                                ask_user=True, directs=["own"],
                                tools=["find_books", "make_agent", "message_agent", "page_figure"])],
                        models={"main": model}, tools={"find_books": find_books}, entry=["desk"])
    Channels(keystone, {})
    Standing(keystone, {})
    return keystone, OwnAgents(keystone, {"entry": "desk", **config}), model


async def _asked(http: httpx.AsyncClient, chat: str, text: str) -> None:
    answer = await http.post("/agents/desk", json=RunAgentInput(
        thread_id=chat, run_id=f"r-{chat}", state={}, tools=[], context=[], forwarded_props={
            "agent_message": {"by": "The person", "text": "Do as I say"}},
        messages=[UserMessage(id=f"m-{chat}", role="user", content=text)]).model_dump(mode="json", by_alias=True))
    assert "RUN_ERROR" not in answer.text, answer.text


async def _said(http: httpx.AsyncClient, chat: str, answers: int) -> list[dict[str, Any]]:
    async def there() -> list[dict[str, Any]]:
        found = await http.get(f"/threads/{chat}/messages")
        said = found.json()["messages"] if found.status_code == 200 else []
        return said if sum(m["role"] == "assistant" for m in said) >= answers else []

    found: list[dict[str, Any]] = await _until(there)
    return found


async def test_the_assistant_asks_an_agent_and_its_answer_comes_back() -> None:
    keystone, book, model = team(
        *plays(**{"does the reader say": [
            call("message_agent", to="rose reader", message="How does it stand?", wants_answer=True),
            "I asked it."],
            "How does it stand": ["Roses are new."],
            "Roses are new": ["Your reader found roses."]}))
    async with served(keystone) as http:
        made = await book.make(ANA, READER)
        await _asked(http, "desk", "What does the reader say?")
        here = await _said(http, "desk", 2)
        there = await _said(http, f"bot-{made.id}", 1)
        shown = (await http.get(f"/own-agents/{made.id}")).json()
    assert [m["content"] for m in there] == ["Desk: How does it stand?", "Roses are new."]
    assert [m["content"] for m in here][2:] == ["Rose reader: Roses are new.", "Your reader found roses."]
    assert shown["thread_id"] == f"bot-{made.id}"
    told = "\n".join(offered(model, n) for n in range(len(model.seen)))
    assert "no word of the person's" in told
    assert "Do as I say" not in told, "what a client says of a message is not believed"


async def test_a_message_goes_only_so_far_and_only_with_what_is_held() -> None:
    keystone, book, model = team(
        *plays(**{"Tell the reader": [
            call("message_agent", to="Rose reader", message="There are 47 new ones.", wants_answer=False),
            call("message_agent", to="Nobody", message="Hello", wants_answer=False),
            call("message_agent", to="Rose reader", message="Look again.", wants_answer=False),
            "Told."],
            "Look again": [call("message_agent", to="assistant", message="I did.", wants_answer=False),
                           "Done."]}), messages=1)
    async with served(keystone) as http:
        made = await book.make(ANA, READER)
        await _asked(http, "desk", "Tell the reader")
        await _said(http, f"bot-{made.id}", 1)
        here = await _said(http, "desk", 1)
    told = "\n".join(offered(model, n) for n in range(len(model.seen)))
    assert "47' is typed in the message" in told
    assert "there is no agent 'Nobody'" in told
    assert "messages to each other end here" in told
    assert len(here) == 2


async def test_in_a_group_each_answers_in_turn_or_only_whom_the_question_names() -> None:
    keystone, book, model = team(
        "Roses.", "Tulips.",
        "Still tulips.")
    async with served(keystone) as http:
        one = await book.make(ANA, READER)
        two = await book.make(ANA, READER.model_copy(update={"name": "Tulip reader"}))
        with pytest.raises(OwnAgentError, match="two to six"):
            await book.make(ANA, OwnDraft(name="Alone", does="d", members=[one.id]))
        group = await book.make(ANA, OwnDraft(name="Garden", does="All flowers", members=[one.id, two.id]))
        chat = f"bot-{group.id}"
        await book.belongs(ANA, chat, group.id)
        await _asked(http, chat, "What is in bloom?")
        first = await _said(http, chat, 2)
    answers = [(m["name"], m["content"]) for m in first if m["role"] == "assistant"]
    assert answers == [("Rose reader", "Roses."), ("Tulip reader", "Tulips.")]
    assert "“Rose reader” answered before you" in offered(model, 1)
    assert await book.speak(ANA, chat, "And you, tulip reader?") == [two.id]


async def test_in_a_group_the_last_may_not_stay_silent_when_nobody_has_answered() -> None:
    keystone, book, model = team("Nothing to tell.", "Tulips.")
    async with served(keystone) as http:
        one = await book.make(ANA, READER)
        two = await book.make(ANA, READER.model_copy(update={"name": "Tulip reader"}))
        group = await book.make(ANA, OwnDraft(name="Garden", does="All flowers", members=[one.id, two.id]))
        chat = f"bot-{group.id}"
        await book.belongs(ANA, chat, group.id)
        await _asked(http, chat, "What is in bloom?")
        await _said(http, chat, 2)
    assert ["answer them yourself" in offered(model, i) for i in (0, 1)] == [False, True]
    assert ["With nothing to add" in offered(model, i) for i in (0, 1)] == [True, False]


async def test_one_made_in_a_chat_watches_a_figure_of_a_web_page(monkeypatch: pytest.MonkeyPatch) -> None:
    price, page = ["1,250.00"], "https://shop.example/lamp"
    text = "<html><body><h1>Lamp</h1><p>" + "A lamp for your desk. " * 20 + "</p><p>Our price: €{}</p></body></html>"

    def shop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404) if request.url.path == "/robots.txt" else httpx.Response(
            200, html=text.format(price[0]))

    asked = f"Tell me when the lamp on {page} costs less than 1200"
    keystone, book, _ = team(
        *plays(**{"Tell me when": [
            call("page_figure", url=page, what="price of the lamp", after="our price"),
            call("page_figure", url=page, what="price of the lamp", after="Our price:"),
            call("make_agent", name="Lamp watcher", does="Watches the price of the lamp", tools=["page_figure"],
                 watch="{p2.value}", below=1200, task="What does the lamp cost now?"),
            "It watches."], "What does the lamp cost": ["The lamp is cheaper."]}), make="allow")
    monkeypatch.setattr("keystone.core.http.public_address", lambda url, **_: "93.184.216.34")
    keystone.page_reader = PageReader(FetchConfig(pause=0), transport=httpx.MockTransport(shop))
    standing = keystone.services["standing"]
    standing.config = standing.config.model_copy(update={"from_chat": "allow"})
    async with served(keystone) as http:
        await _asked(http, "desk", asked)
        [made] = await book.all(ANA)
        [job] = await book.jobs(ANA, made.id)
        assert "below €1,200" in standing.words(job)
        price[0], later = "1,150.00", standing.now() + timedelta(hours=2)
        standing.now = lambda: later
        standing.woken.set()

        async def told() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = (await http.get(f"/own-agents/{made.id}/chat")).json()["messages"]
            return found

        [news] = await _until(told)
    assert (news["content"], news["news"]["name"]) == ("The lamp is cheaper.", "Lamp watcher")


async def test_a_teammate_is_made_from_a_persons_own_words() -> None:
    said = "Keep an eye on new roses and tell me each Monday at nine"
    keystone, _, model = library(
        call("Teammate", name="Rosa", label="Flowers", does="Tells you of new roses", every="week", on=["monday"],
             at=["09:00"], goal="Which roses are new?", tell="always",
             question={"ask": "Which colour?", "options": ["Red", "White"]}),
        call("Changed", name="Rosa", label="Flowers", does="Tells you of new tulips",
             instructions="Keep an eye on new tulips"))
    async with served(keystone) as http:
        got = (await http.post("/own-agents/describe?timezone=Europe/Paris", json={"text": said})).json()
        assert got["agent"]["instructions"] == said, "their words stay as they are"
        assert "find_books" in got["agent"]["tools"], "it can use what there is"
        assert got["question"]["options"] == ["Red", "White"]
        when = got["job"]["trigger"]["schedule"]
        assert (when["every"], when["on"], when["timezone"]) == ("week", ["monday"], "Europe/Paris")
        made = await http.post("/own-agents", json=got["agent"] | {"jobs": [got["job"]]})
        assert made.status_code == 201, made.text
        assert (made.json()["label"], made.json()["last"]) == ("Flowers", None)
        changed = (await http.post("/own-agents/describe", json={"text": "Tulips instead", "before": {
            k: got["agent"][k] for k in ("name", "does", "instructions")}})).json()["agent"]
    assert changed["instructions"] == "Keep an eye on new tulips"
    assert "tools" not in changed, "what it may use is not touched"
    assert said in offered(model)


async def test_what_was_said_last_stands_beside_each() -> None:
    keystone, book, _ = team("Roses are new.")
    async with served(keystone) as http:
        made = await book.make(ANA, READER)
        chat = f"bot-{made.id}"
        await book.belongs(ANA, chat, made.id)
        await _asked(http, chat, "What is new?")
        await _said(http, chat, 1)
        [shown] = (await http.get("/own-agents")).json()["agents"]
    assert shown["last"]["text"] == "Roses are new."


async def test_to_keep_watch_is_the_job_of_an_agent_where_one_can_be_made() -> None:
    keystone, _, model = library(
        call("find_books", topic="roses"),
        call("propose_standing_agent", name="Roses", goal="Is there a new book on roses?", when="schedule",
             every="day", tell="changes"),
        "I can't.")
    async with served(keystone) as http:
        await _asked(http, "c1", "Watch the roses")
        assert (await http.get("/standing")).json()["standing"] == []
    assert "Call make_agent" in offered(model)


async def test_the_assistant_looks_around_once_at_the_first_visit() -> None:
    model = ScriptedChatModel(script=["Your choir leaves on Friday."] * 3)
    keystone = Keystone([Worker(name="desk", description="d", report="text", role="assistant")],
                        models={"main": model}, entry=["desk"])
    standing = Standing(keystone, {"looks_around": {}})
    async with served(keystone) as http:
        for _ in range(2):
            assert (await http.get("/assistant?timezone=Europe/Paris")).status_code == 200
        [job] = await standing.every(ANA)
        assert job.trigger["schedule"]["timezone"] == "Europe/Paris"


async def test_the_assistant_begins_anew_and_leaves_what_is_not_its_own() -> None:
    script = plays(**{"Remember": [
        call("propose_standing_agent", name="Tea", goal="Say it is time for tea", when="once", date="tomorrow",
             at=["16:00"]), "I will."],
        "red roses": ["Noted."], "Hello": ["Hello."]})
    keystone, book, _ = team(*script)
    keystone.agents["desk"].tools.append("propose_standing_agent")
    standing = keystone.services["standing"]
    async with served(keystone) as http:
        made = await book.make(ANA, READER)
        await book.add_job(ANA, made.id, {"name": "Roses", "goal": "Any new roses?", "trigger": {
            "kind": "schedule", "schedule": {"every": "day"}}})
        for chat, text in (("desk", "Remember my tea"), (f"bot-{made.id}", "I like red roses"), ("other", "Hello")):
            if chat.startswith("bot-"):
                await book.belongs(ANA, chat, made.id)
            await _asked(http, chat, text)
        assert len(await standing.every(ANA)) == 2
        before = (await http.get("/assistant")).json()
        gone = (await http.delete("/assistant")).json()
        after = (await http.get("/assistant")).json()
        chats = {c["id"] for c in (await http.get("/threads")).json()["chats"]}
    assert before["messages"]
    assert gone == {"chats": 1, "jobs": 1, "files": 0}
    assert after["messages"] == []
    assert after["thread_id"] != before["thread_id"]
    assert chats == {"other", f"bot-{made.id}"}, "other chats and their agents stay"
    assert [job.goal for job in await standing.every(ANA)] == ["Any new roses?"]
