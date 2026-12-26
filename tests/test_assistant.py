"""One assistant that a person talks to: it hands longer work to other agents in chats of their own, follows it, and
says what came of it."""

import asyncio
import re
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from ag_ui.core import RunAgentInput, UserMessage
from langchain_core.messages import BaseMessage
from langchain_core.tools import tool

from keystone.agents import Keystone
from keystone.channels import Channels
from keystone.core.errors import ConfigError
from keystone.core.mailbox import TOP
from keystone.core.principal import Principal
from keystone.core.said import PackWords, claimed, longer_work
from keystone.core.specs import Worker, WorkerSpec
from keystone.core.tooling import ToolMeta, with_meta
from keystone.models.queue import ModelQueue
from keystone.models.scripted import ScriptedChatModel, call, calls
from keystone.own_agents import OwnAgents
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.standing import Standing
from keystone.testing.serving import running
from keystone.tools import tool as keystone_tool
from keystone.voice import Voice

ANA = Principal(user_id="ana")
STEPS = {"normal": {}, "thorough": {"limits": {"model_calls": 7}, "words": "Look for what speaks against it too."}}


def says(text: str) -> BaseMessage:
    return call("submit_report", findings=[text])


def shown(messages: list[BaseMessage]) -> str:
    return "\n".join(str(m.text) for m in messages)


class Office:
    """A desk that people talk to, and an analyst that works for it, on a server."""

    def __init__(self, front: list[Any], back: list[Any] = (), *, more: dict[str, Any] | None = None,  # type: ignore[assignment]
                 analyst: dict[str, Any] | None = None, channels: dict[str, Any] | None = None,
                 more_tools: Sequence[Any] = (), **options: Any) -> None:
        self.gate = asyncio.Event()

        @tool
        async def dig() -> str:
            """Look into something for long."""
            await self.gate.wait()
            return "it rained"

        self.front, self.back = ScriptedChatModel(script=front), ScriptedChatModel(script=list(back))
        desk = {"name": "desk", "kind": "worker", "description": "answers people", "report": "text", "model": "front",
                "directs": ["analyst"], "tools": ["open_thread"], **(more or {})}
        works = {"name": "analyst", "kind": "worker", "description": "looks into loans", "report": "text",
                 "model": "back", "tools": [dig, *more_tools], **(analyst or {})}
        other = Worker(name="cook", description="cooks", report="text", model="back")
        self.keystone = Keystone([WorkerSpec.model_validate(desk), WorkerSpec.model_validate(works), other],
                                 models={"front": self.front, "back": self.back}, default_model="front",
                                 entry=["desk", "analyst", "cook"], **options)
        Channels(self.keystone, channels or {})
        self.http: httpx.AsyncClient
        self.app: Any = None

    @asynccontextmanager
    async def open(self, **config: Any) -> AsyncIterator["Office"]:
        self.app = create_app(self.keystone, ServerConfig.model_validate({"title_model": "off", **config}))
        async with running(self.app) as url, httpx.AsyncClient(base_url=url, timeout=10) as self.http:
            yield self

    async def ask(self, text: str, chat: str = "talk", agent: str = "desk", id: str | None = None, **props: Any
                  ) -> str:
        """The events of the answer."""
        return await self._sent(chat, agent, [UserMessage(id=id or uuid.uuid4().hex, role="user", content=text)],
                                **props)

    async def _sent(self, chat: str, agent: str, messages: list[Any], **props: Any) -> str:
        asked = RunAgentInput(thread_id=chat, run_id=uuid.uuid4().hex, state={}, tools=[], context=[],
                              forwarded_props=props, messages=messages)
        return (await self.http.post(f"/agents/{agent}", json=asked.model_dump(mode="json", by_alias=True),
                                     headers={"accept": "text/event-stream"})).text

    async def answer(self, said: str, chat: str = "talk") -> str:
        """The person answers what the chat waits for."""
        return await self._sent(chat, "desk", [], command={"resume": said})

    async def get(self, path: str) -> Any:
        return (await self.http.get(path)).json()

    async def work(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = (await self.get("/work"))["work"]
        return found

    async def post(self, path: str, **body: Any) -> Any:
        return (await self.http.post(path, json=body)).json()

    async def begun(self) -> dict[str, Any]:
        """The one piece of work, once it is at work and waits at the gate."""
        async def at_it() -> Any:
            return self.back.seen and [w for w in await self.work() if w["status"] == "working"]

        return dict((await self.until(at_it))[0])

    async def until(self, holds: Callable[[], Any]) -> Any:
        async with asyncio.timeout(10):
            while not (found := await holds()):  # noqa: ASYNC110 - it is asked over HTTP
                await asyncio.sleep(0.02)
        return found

    async def ended(self, count: int = 1) -> list[dict[str, Any]]:
        """The work, once so many pieces have come to an end."""
        async def all_over() -> Any:
            found = await self.work()
            return found if len(found) == count and all(w["status"] not in (None, "working") for w in found) else None

        found: list[dict[str, Any]] = await self.until(all_over)
        return found


async def test_the_work_goes_to_the_agent_asked_for_at_that_depth() -> None:
    front = [call("open_thread", title="Loans", about="only Harbour", agent="analyst", depth="thorough"), "Under way."]
    async with Office(front, ["Loans rose."], depth=STEPS).open() as office:
        events = await office.ask("Look into the loans of Harbour and Hill")
        assert '"agent":"analyst","depth":"thorough","takes":null' in events
        [work] = await office.ended()
        assert (work["title"], work["agent"], work["depth"], work["status"]) == (
            "Loans", "analyst", "thorough", "finished")
        read = shown(office.back.seen[0])
        assert "Look into the loans of Harbour and Hill\n\nThis chat is for: only Harbour" in read
        assert "Look for what speaks against it too." in read
        steps = {c["id"]: c.get("steps") for c in await office.get("/capabilities")}
        assert steps["depth"] == ["normal", "thorough"]


@pytest.mark.parametrize(("place", "opens", "said"), [("jobs", True, "“Jobs” is open"),
                                                      ("Nowhere", False, "There are: Jobs, Notes")])
async def test_it_knows_what_is_open_and_opens_another_place(place: str, opens: bool, said: str) -> None:
    async with Office([call("open_screen", place=place), "There."], more={"tools": ["open_screen"]}).open() as office:
        events = await office.ask("Show me the jobs", screen={
            "at": "Bots", "shows": "Fare watch", "places": ["Jobs", "Notes"]})
        assert ('"keystone.screen.open"' in events) is opens
        assert "Bots: Fare watch" in shown(office.front.seen[0])
        assert said in shown(office.front.seen[-1])


def test_only_the_assistant_is_told_how_one_works() -> None:
    office = Office([], more={"role": "assistant"})
    told = {name: office.keystone.builder.prompt_for(office.keystone.agent(name)) for name in ("desk", "analyst")}
    assert "What they tell you to do, you do" in told["desk"]
    assert "with open_thread" in told["desk"]
    assert "make_agent" not in told["desk"], "only what it has a tool for"
    assert "own assistant" not in told["analyst"]


async def test_how_long_such_work_takes_is_known_after_five() -> None:
    front = [call("open_thread", title="Loans", agent="analyst"), "Under way."]
    async with Office(front, ["It rained."] * 6).open() as office:
        for n in range(5):
            await office.ask("Look out of the window", chat=f"window{n}", agent="analyst")
        assert re.search(r'"takes":\d', await office.ask("Look into the loans"))


async def test_a_job_runs_at_its_depth() -> None:
    async with Office([], ["Loans rose."], depth=STEPS).open() as office:
        job = await office.post("/standing", name="Loans", goal="Look into the loans", entry="analyst",
                                depth="thorough", trigger={"kind": "schedule", "schedule": {"every": "day"}})
        assert "thorough" in job["runs"]
        await office.post(f"/standing/{job['id']}/run")
        await news_of(office)
        assert "Look for what speaks against it too." in shown(office.back.seen[0])


async def test_an_agent_that_is_not_directed_gets_no_work() -> None:
    async with Office([call("open_thread", title="Soup", agent="cook"), "No."]).open() as office:
        await office.ask("Make soup")
        assert "there is no agent 'cook' for this. use one of: analyst" in shown(office.front.seen[1])
        assert await office.work() == []


async def test_a_date_of_its_own_keeps_no_chat_from_being_opened() -> None:
    front = [call("open_thread", title="Loans review \u2014 24 Dec 2026", agent="analyst",
                  about="Only Harbour. As of 24 December 2026."), "Under way."]
    async with Office(front, ["Loans rose."]).open() as office:
        await office.ask("Look into the loans")
        [work] = await office.ended()
        assert work["title"] == "Loans review"
        assert "This chat is for: Only Harbour." in shown(office.back.seen[0])
        assert "2026" not in office.back.seen[0][-1].text.split("Today is")[0]


async def test_what_this_was_goes_along() -> None:
    front = ["Harbour lost readers.", call("open_thread", title="Why", agent="analyst", with_chat=True), "Under way."]
    async with Office(front, ["The roof leaked."]).open() as office:
        await office.ask("How does Harbour do?")
        await office.ask("Take this to a chat of its own and find out why")
        await office.ended()
        read = shown(office.back.seen[0])
        assert "How does Harbour do?" in read
        assert "Harbour lost readers." in read


def test_who_is_directed_must_be_there() -> None:
    with pytest.raises(ConfigError, match="problem") as refused:
        Keystone([Worker(name="desk", description="d", directs=["nobody"])], models={"main": ScriptedChatModel()})
    assert refused.value.problems[0].code == "agents.unknown_directed"


async def test_a_question_has_a_depth_of_its_own_or_the_normal_one() -> None:
    model = ScriptedChatModel(script=["Rain.", "Sun."])
    keystone = Keystone([Worker(name="desk", description="d", report="text")], models={"main": model},
                        depth={"normal": {"words": "Be brief."}, "deep": {"words": "Read everything."}})
    await keystone.ask("What is new?")
    await keystone.ask("What is new?", depth="deep")
    assert ["Be brief." in shown(s) for s in model.seen] == [True, False]
    assert "Read everything." in shown(model.seen[1])


async def test_a_depth_nobody_named_is_refused() -> None:
    async with Office([], depth=STEPS).open() as office:
        said = await office.ask("What is new?", depth="bottomless")
        assert "depth.unknown" in said


async def test_looks_of_one_kind_have_a_limit() -> None:
    made: list[str] = []

    @tool
    def look(at: str) -> str:
        """Look at one shelf."""
        made.append(at)
        return "nothing new"

    script = [calls(("look", {"at": "a"}), ("look", {"at": "b"}), ("look", {"at": "c"})), call("look", at="d"),
              "The shelves are empty."]
    model = ScriptedChatModel(script=script)
    keystone = Keystone([Worker(name="desk", description="d", report="text", tools=[look])], models={"main": model},
                        depth={"normal": {"limits": {"tools": {"look, peek": 2}}}})
    reply = await keystone.ask("What is on the shelves?")
    assert made == ["a", "b"]
    assert reply.text == "The shelves are empty."
    assert "this task may take 2 calls of look and peek" in shown(model.seen[-1])


HANDS = {"tools": ["open_thread", "work_status", "change_work", "follow_up"]}
TELLS: dict[str, Any] = {"channels": {"tell_when_done": True}}


def opens(*titles: str) -> Any:
    return calls(*(("open_thread", {"title": t, "about": f"only {t}", "agent": "analyst"}) for t in titles))


async def news_of(office: Office, count: int = 1) -> list[dict[str, Any]]:
    async def told() -> Any:
        await office.app.state.clock.tick()
        found = (await office.get("/standing/news"))["news"]
        return found if len(found) >= count else None

    found: list[dict[str, Any]] = await office.until(told)
    return found


async def test_what_one_question_gave_away_is_told_together() -> None:
    front = [opens("Harbour", "Hill"), "Both are under way.", call("work_status", names=["Harbour", "Hill"]),
             "Harbour gained readers and Hill lost some."]
    async with Office(front, ["Harbour gained readers.", "Hill lost readers."], more=HANDS, **TELLS).open() as office:
        await office.ask("Look into Harbour and Hill")
        [news] = await news_of(office)
        assert news["text"] == "Harbour gained readers and Hill lost some."
        read = shown(office.front.seen[2])
        assert "“Harbour” has ended." in read
        assert "“Hill” has ended." in read
        assert "Harbour gained readers." in shown(office.front.seen[3])
        assert "The person is told when it has ended." in shown(office.front.seen[1])
        await office.app.state.clock.tick()
        await office.app.state.clock.settle()
        assert len((await office.get("/standing/news"))["news"]) == 1
        [job] = (await office.get("/standing"))["standing"]
        assert (job["by_code"], job["trigger"]["kind"]) == (True, "thread_done")


async def test_what_was_stopped_is_told_as_stopped() -> None:
    front = [opens("Harbour"), "It is under way.", call("work_status", names=["Harbour"]), "Harbour was stopped."]
    async with Office(front, [call("dig")], more=HANDS, **TELLS).open() as office:
        await office.ask("Look into Harbour")
        work = await office.begun()
        await office.post(f"/threads/{work['id']}/runs/{work['run_id']}/cancel")
        [news] = await news_of(office)
        assert news["text"] == "Harbour was stopped."
        assert "“Harbour” was stopped." in shown(office.front.seen[2])


async def test_work_that_waits_for_the_person_is_told_too() -> None:
    front = [opens("Harbour"), "It is under way.", call("work_status", names=["Harbour"]), "Harbour asks something."]
    async with Office(front, [call("ask_user", question="Which year?")], more=HANDS, analyst={"tools": ["ask_user"]},
                      **TELLS).open() as office:
        await office.ask("Look into Harbour")
        [news] = await news_of(office)
        assert news["text"] == "Harbour asks something."
        assert "“Harbour” waits for your answer in its chat." in shown(office.front.seen[2])


async def test_a_pause_of_everything_loses_no_news() -> None:
    front = [opens("Harbour"), "It is under way.", call("work_status", names=["Harbour"]), "Harbour gained readers."]
    async with Office(front, [call("dig"), "Harbour gained readers."], more=HANDS, **TELLS).open() as office:
        await office.ask("Look into Harbour")
        await office.begun()
        await office.post("/pause")
        office.gate.set()
        await office.ended()
        await office.app.state.clock.tick()
        assert (await office.get("/standing/news"))["news"] == []
        await office.post("/resume")
        assert [n["text"] for n in await news_of(office)] == ["Harbour gained readers."]


async def test_nobody_is_told_of_incognito_work() -> None:
    front = [opens("Harbour"), "Look there for it."]
    async with Office(front, ["Harbour gained readers."], more=HANDS, **TELLS).open() as office:
        await office.ask("Look into Harbour", incognito=True)
        await office.ended()
        assert "Nobody tells the person when it has ended" in shown(office.front.seen[1])
        assert (await office.get("/standing"))["standing"] == []


async def test_a_person_can_switch_the_telling_off() -> None:
    front = [opens("Harbour"), "It is under way.", call("work_status", names=["Harbour"]), "Harbour gained readers.",
             opens("Hill"), "Look there for it."]
    async with Office(front, ["Harbour gained readers.", "Hill too."], more=HANDS, **TELLS).open() as office:
        await office.ask("Look into Harbour")
        await news_of(office)
        [job] = (await office.get("/standing"))["standing"]
        await office.post(f"/standing/{job['id']}/pause")
        await office.ask("Look into Hill")
        await office.ended(2)
        assert "Nobody tells the person when it has ended" in shown(office.front.seen[5])


async def test_stop_that() -> None:
    front = [opens("Harbour"), "It is under way.", call("change_work", changes=[{"name": "harbour", "change": "stop"}]),
             "It is stopped."]
    async with Office(front, [call("dig")], more=HANDS).open() as office:
        await office.ask("Look into Harbour")
        await office.begun()
        await office.ask("Stop that")
        [work] = await office.ended()
        assert work["status"] == "cancelled"
        assert "“Harbour” is stopped." in shown(office.front.seen[3])


async def test_where_several_fit_nothing_changes() -> None:
    front = [opens("Harbour loans", "Hill loans"), "Under way.",
             call("change_work", changes=[{"name": "loans", "change": "stop"}]), "Which one?"]
    async with Office(front, [call("dig"), call("dig"), "Done.", "Done."], more=HANDS).open() as office:
        await office.ask("Look into the loans of Harbour and Hill")
        await office.until(lambda: _is(len(office.back.seen) == 2))
        await office.ask("Stop the loans")
        said = shown(office.front.seen[3])
        assert "several are called something like 'loans'" in said
        assert "“Harbour loans”" in said
        assert [w["status"] for w in await office.work()] == ["working", "working"]
        office.gate.set()
        await office.ended(2)


async def _is(so: bool) -> bool:
    return so


async def test_a_job_that_is_only_proposed_is_not_paused() -> None:
    front = [call("propose_standing_agent", name="Daily letters", goal="Count the letters", when="schedule",
                  every="day", at=["08:00"]), "It waits for your yes.",
        call("change_work", changes=[{"name": "letters", "change": "stop"}]), "It does not run yet."]
    hands = {"tools": [*HANDS["tools"], "propose_standing_agent"]}
    async with Office(front, more=hands).open() as office:
        await office.ask("Count the letters every day")
        await office.ask("Pause that one")
        assert "“Daily letters” does not run yet" in shown(office.front.seen[-1])


@pytest.mark.parametrize("yes", [True, False])
async def test_a_job_changes_on_the_persons_yes(yes: bool) -> None:
    front = [call("change_work", changes=[{"name": "letters", "change": "change", "at": ["09:00"],
                                           "depth": "thorough"}]), "As you say."]
    async with Office(front, more=HANDS, depth=STEPS).open() as office:
        made = await office.post("/standing", name="Weekly letters", goal="Count the letters", trigger={
            "kind": "schedule", "schedule": {"every": "week", "on": ["sunday"], "at": "08:00"}})
        await office.ask("Make the letters nine o'clock, and look deeper")
        asked = (await office.get("/threads/talk/messages"))["waiting"][0]
        assert asked["value"]["question"] == "Change “Weekly letters” to: at 09:00, thorough work?"
        await office.answer("Yes" if yes else "No")
        runs = (await office.get(f"/standing/{made['id']}"))["runs"]
        assert runs == ("every Sunday at 09:00 (UTC), thorough work" if yes else "every Sunday at 08:00 (UTC)")


async def test_one_question_at_a_time() -> None:
    both = calls(("change_work", {"changes": [{"name": "letters", "change": "delete"}]}),
                 ("change_work", {"changes": [{"name": "bills", "change": "delete"}]}))
    async with Office([both, "One is gone."], more=HANDS).open() as office:
        for name in ("Letters", "Bills"):
            await office.post("/standing", name=name, goal="Count them", trigger={
                "kind": "schedule", "schedule": {"every": "day"}})
        await office.ask("Delete both")
        assert len((await office.get("/threads/talk/messages"))["waiting"]) == 1
        await office.answer("Yes")
        assert "another question to the person is open" in shown(office.front.seen[1])
        assert len((await office.get("/standing"))["standing"]) == 1


async def test_a_change_reaches_the_work_and_a_question_waits_its_turn() -> None:
    front = [opens("Harbour"), "Under way.", call("follow_up", name="Harbour", message="Leave the kiosk out",
                                                  kind="change"), "It knows.",
             call("follow_up", name="Harbour", message="And how does Hill compare?", kind="question"), "It is asked."]
    async with Office(front, [call("dig"), "Harbour gained readers.", "Hill lost some."], more=HANDS).open() as office:
        await office.ask("Look into Harbour")
        work = await office.begun()
        await office.ask("Leave the kiosk out")
        await office.ask("And how does Hill compare?")
        assert "“Harbour” (analyst): at work" in shown(office.front.seen[2])
        office.gate.set()
        await office.until(lambda: _is(len(office.back.seen) == 3))
        await office.ended()
        assert "Leave the kiosk out" in shown(office.back.seen[1])
        chat = (await office.get(f"/threads/{work['id']}/messages"))["messages"]
        assert [m["content"] for m in chat if m["role"] == "user"][1:] == ["And how does Hill compare?"]
        assert chat[-1]["content"] == "Hill lost some."


async def test_work_that_has_ended_goes_on_in_its_chat_and_one_that_stood_still_too() -> None:
    front = [opens("Harbour"), "Under way.", call("follow_up", name="harbour", message="Why?", kind="question"),
             "It is asked."]
    async with Office(front, [call("dig"), "The roof leaked."], more=HANDS).open() as office:
        await office.ask("Look into Harbour")
        work = await office.begun()
        await office.post(f"/threads/{work['id']}/runs/{work['run_id']}/cancel")
        await office.ask("Why?")
        await office.until(lambda: _is(len(office.back.seen) == 2))
        [work] = await office.ended()
        assert work["status"] == "finished"


async def test_a_message_to_no_work_says_what_there_is() -> None:
    front = [opens("Harbour"), "Under way.", call("follow_up", name="Valley", message="Why?", kind="question"), "Hm."]
    async with Office(front, ["Harbour gained readers."], more=HANDS).open() as office:
        await office.ask("Look into Harbour")
        await office.ended()
        await office.ask("Why?")
        assert "nothing is called 'Valley'. there is: “Harbour”." in shown(office.front.seen[3])


async def test_what_came_too_late_is_asked_next() -> None:
    answers = ["Harbour gained readers.", "Without the kiosk it lost some."]
    async with Office([opens("Harbour"), "Under way."], answers, more=HANDS).open() as office:
        async def late(ctx: Any, ending: Any) -> None:
            """The person says something when the last word is written."""
            if not ctx.thread_id.endswith("talk") and len(office.back.seen) == 1:
                ctx.mailbox.post(TOP, "Leave the kiosk out", from_person=True)

        office.keystone.on_end.append(late)
        await office.ask("Look into Harbour")
        await office.until(lambda: _is(len(office.back.seen) == 2))
        [work] = await office.ended()
        chat = (await office.get(f"/threads/{work['id']}/messages"))["messages"]
        assert [m["content"] for m in chat][-2:] == ["Leave the kiosk out", "Without the kiosk it lost some."]


@pytest.mark.parametrize(("text", "may_be"), [
    ("I've started it in a chat of its own.", {"starts"}),
    ("I’ll let you know when it is done.", {"starts", "arranges"}),
    ("I'll remember that.", {"remembers"}), ("I've proposed a weekly count.", {"arranges"}),
    ("I have stopped both.", {"changes"}), ("Ich habe die Arbeit gestartet.", {"starts"}),
    ("Shall I say that I've started it?", None), ("If you say yes, I'll let you know when it is done.", None),
    ("I haven't started it.", None), ("I will remember it for this chat only.", None),
    ("I've started with the harbour.", None), ("The harbour branch started late.", None)])
def test_what_an_answer_says_was_done(text: str, may_be: set[str] | None) -> None:
    german = PackWords.model_validate({"de": {"does": {"starts": [r"\bich habe\b.*\bgestartet\b"]}}})
    assert [does for _, does in claimed(text, german)] == ([may_be] if may_be else [])


@pytest.mark.parametrize(("asked", "said", "counts"), [
    ("Stop it for good", "Your daily report is deleted.", True), ("stop that", "Both have been paused.", True),
    ("and call it Tea", "Done, it's now called Tea.", True),
    ("Did you delete it?", "Yes, it is deleted.", False), ("How is the line?", "The 14:05 is cancelled.", False)])
def test_a_change_is_claimed_without_i_when_one_was_asked_for(asked: str, said: str, counts: bool) -> None:
    assert bool(claimed(said, asked=asked)) is counts


CHECKED: dict[str, Any] = {"report": {}}


async def test_what_the_answer_says_it_started_was_started() -> None:
    front = [says("I've started it and tell you soon."), opens("Harbour"),
             says("I've started it in a chat of its own."), says("Yes, I've started it."),
             says("Yes, I've started it.")]
    async with Office(front, ["Harbour gained readers."], more=HANDS | CHECKED).open() as office:
        said = await office.ask("Look into Harbour")
        assert "no tool did that for this question: call " in shown(office.front.seen[1])
        assert "may not have been done" not in said
        assert len(await office.work()) == 1
        said = await office.ask("Did you?")  # an earlier question's tool did, so it is asked once
        assert "no tool did that" in shown(office.front.seen[4])
        assert "may not have been done" not in said


async def test_what_was_never_done_is_marked() -> None:
    async with Office([says("I've started it.") for _ in range(3)], more=HANDS | CHECKED).open() as office:
        assert "this may not have been done: “I've started it”" in await office.ask("Look into Harbour")


@pytest.mark.parametrize(("question", "longer"), [
    ("i want you to analyze yesterday's loans", True), ("Research the harbour branch, please", True),
    ("Write me a report on the festival", True), ("An in-depth look at the kiosk", True),
    ("Untersuche die Ausleihen", True),
    ("How did the branch do yesterday?", False), ("What do analysts say about the kiosk?", False),
    ("What does the research say?", False), ("Where is the report on the festival?", False),
    ("Quickly analyse the loans", False), ("Analyse the loans in one line", False),
    ("Untersuche kurz die Ausleihen", False)])
def test_what_asks_for_longer_work(question: str, longer: bool) -> None:
    german = PackWords.model_validate({"de": {"longer": [r"^untersuche\b"], "at_once": [r"\bkurz\b"]}})
    assert longer_work(question, german) is longer


ASSISTANT = HANDS | {"role": "assistant"}
SENDS_ON: dict[str, Any] = {"channels": {"long_work": "send_on"}}


def looks_up(**long: Any) -> tuple[Any, list[str]]:
    looked: list[str] = []

    @tool
    async def shelf(kind: str = "book") -> str:
        """Look at a shelf."""
        looked.append(kind)
        return "The shelves are empty."

    return with_meta(shelf, **long), looked


async def test_longer_work_goes_to_a_chat_of_its_own() -> None:
    shelf, looked = looks_up()
    front = [calls(("shelf", {}), ("shelf", {"kind": "map"})), opens("Loans"), call("shelf"), "It is under way.",
             call("shelf"), "They are empty."]
    async with Office(front, ["Loans rose."], more=ASSISTANT | {"tools": [*HANDS["tools"], shelf]}, **SENDS_ON
                      ).open() as office:
        await office.ask("Analyse the loans", chat="desk")
        assert shown(office.front.seen[1]).count("Not done: this is longer work") == 2
        assert "Not done: the chat you opened does this work" in shown(office.front.seen[3])
        assert looked == []
        await office.ended()
        await office.ask("What is on the shelves?", chat="desk")
        assert looked == ["book"]


async def test_the_answer_itself_is_never_held_back() -> None:
    front = [opens("Loans"), call("submit_report", findings=["It covers 3 branches."]),
             call("edit_report", changes={"findings[0]": "It is under way."})]
    async with Office(front, ["Loans rose."], more=ASSISTANT | CHECKED, **SENDS_ON).open() as office:
        assert "It is under way." in await office.ask("Analyse the loans")


async def test_longer_work_is_done_where_it_was_asked_for_in_another_chat() -> None:
    shelf, looked = looks_up()
    hands = ASSISTANT | {"tools": [*HANDS["tools"], shelf]}
    async with Office([call("shelf"), "They are empty."], more=hands, **SENDS_ON).open() as office:
        await office.ask("Analyse the loans", chat="loans")
        assert looked == ["book"]


async def test_nobody_ends_without_an_answer() -> None:
    shelf, looked = looks_up()
    front = [call("shelf"), call("shelf"), "They are empty."]
    async with Office(front, more=ASSISTANT | {"tools": [*HANDS["tools"], shelf]}, **SENDS_ON).open() as office:
        assert "They are empty." in await office.ask("Analyse the loans", chat="desk")
        assert looked == ["book"]


@pytest.mark.parametrize(("more", "ran"), [(ASSISTANT, ["book"]), (HANDS, ["map", "book"])])
async def test_what_is_long_by_nature_is_never_made_in_the_assistants_chat(more: Any, ran: list[str]) -> None:
    shelf, looked = looks_up(long={"kind": ["map"]})
    front = [call("shelf", kind="map"), call("shelf"), "They are empty."]
    async with Office(front, more=more | {"tools": [*HANDS["tools"], shelf]}, **SENDS_ON).open() as office:
        await office.ask("Show me the map", chat="desk")
        assert looked == ran


async def test_the_chat_that_got_the_work_does_it() -> None:
    shelf, looked = looks_up()

    def either(messages: list[BaseMessage]) -> Any:
        """Both chats are at work at once."""
        last = str(messages[-1].name)
        return {"open_thread": "Under way.", "shelf": "They are empty."}.get(last) or call("shelf")

    more = ASSISTANT | {"tools": [*HANDS["tools"], shelf], "directs": []}
    front = [call("open_thread", title="Loans"), either, either, either]
    async with Office(front, more=more, **SENDS_ON).open() as office:
        await office.ask("Analyse the loans")
        await office.ended()
        assert looked == ["book"]


def test_a_project_has_one_assistant_that_people_talk_to() -> None:
    def cooks(name: str) -> Worker:
        return Worker(name=name, description="cooks", report="text", role="assistant")

    with pytest.raises(ConfigError, match="a project has one"):
        Keystone([cooks("cook"), cooks("baker")], models=ScriptedChatModel(script=[]), entry=["cook", "baker"])
    with pytest.raises(ConfigError, match="nobody can talk to it"):
        Keystone([cooks("cook"), Worker(name="baker", description="bakes", report="text")],
                 models=ScriptedChatModel(script=[]), entry=["baker"])


async def test_a_question_asked_again_with_its_id_is_answered_anew() -> None:
    async with Office(["It rains.", "The sun is out."]).open() as office:
        await office.ask("How is the weather?", id="first")
        await office.ask("How is the weather?", id="first")
        chat = (await office.get("/threads/talk/messages"))["messages"]
        assert [m["content"] for m in chat] == ["How is the weather?", "The sun is out."]
        assert all(m["at"] for m in chat)


QUICK: dict[str, Any] = {"hands_on_to": ["analyst"]}


async def handed_on(office: Office, chat: str = "talk") -> dict[str, Any]:
    async def answered() -> Any:
        found = await office.get(f"/threads/{chat}/messages")
        return found if found["running"] is None and len(found["messages"]) % 2 == 0 else None

    return dict(await office.until(answered))


async def test_a_question_is_handed_on_in_the_same_chat() -> None:
    front = [call("hand_on", to="analyst"), "It rains."]
    async with Office(front, [call("dig"), "Loans rose."], more=QUICK).open() as office:
        said = await office.ask("Look into the loans", id="q")
        assert '"name":"keystone.work.handed_on"' in said
        [run] = re.findall(r'"run_id":"(q-[0-9a-f]+)"', said)
        await office.until(lambda: _is(len(office.back.seen) == 1))
        while_at_it = await office.get("/threads/talk/messages")
        assert ([m["id"] for m in while_at_it["messages"]], while_at_it["agent"]) == (["q"], "desk")
        await office.post("/threads/talk/queue", text="How is the weather?")
        office.gate.set()
        assert "Loans rose." in (await office.http.get(f"/threads/talk/runs/{run}/stream")).text
        await office.until(lambda: _is(len(office.front.seen) == 2))
        chat = await handed_on(office)
        assert [m["content"] for m in chat["messages"]] == [
            "Look into the loans", "Loans rose.", "How is the weather?", "It rains."]
        assert len((await office.get("/threads"))["chats"]) == 1


async def test_a_question_is_handed_on_once() -> None:
    back = [call("hand_on", to="desk"), "Loans rose."]
    async with Office([call("hand_on", to="analyst")], back, more=QUICK, analyst={"hands_on_to": ["desk"]}
                      ).open() as office:
        await office.ask("Look into the loans")
        await office.until(lambda: _is(len(office.back.seen) == 2))
        assert "this question was handed on to you. answer it yourself" in shown(office.back.seen[1])
        assert (await handed_on(office))["messages"][-1]["content"] == "Loans rose."


async def test_a_question_is_not_handed_on_while_somebody_speaks() -> None:
    async with Office([call("hand_on", to="analyst"), "Loans rose."], more=QUICK).open() as office:
        await office.ask("Look into the loans", spoken=True)
        assert "the person waits for you to speak" in shown(office.front.seen[1])


async def test_what_the_person_chose_is_handed_on_before_a_model_is_asked() -> None:
    async with Office([], ["Loans rose."], more=QUICK).open() as office:
        await office.ask("Look into the loans", hand_on_to="analyst")
        await office.until(lambda: _is(len(office.back.seen) == 1))
        found = await handed_on(office)
        assert (found["messages"][-1]["content"], found["agent"]) == ("Loans rose.", "desk")
        assert "agent.not_handed_to" in await office.ask("And now?", hand_on_to="cook")


async def test_a_stopped_question_goes_to_nobody() -> None:
    async def stopped(ctx: Any, ending: Any) -> None:
        raise RuntimeError("the run fails at its end")

    async with Office([call("hand_on", to="analyst")], ["Loans rose."], more=QUICK).open() as office:
        office.keystone.on_end.append(stopped)
        await office.ask("Look into the loans")
        await asyncio.sleep(0.2)
        assert office.back.seen == []
        assert (await office.get("/threads/talk/queue"))["running"] is None


async def test_what_takes_long_is_not_made_by_the_quick_one() -> None:
    shelf, looked = looks_up(long=True)
    async with Office([call("shelf"), "I can't."], more=QUICK | {"tools": [shelf]}).open() as office:
        await office.ask("Show me the shelves")
        assert "this takes minutes, and is made by one of: analyst" in shown(office.front.seen[1])
        assert looked == []


async def test_the_assistant_has_one_lasting_chat_and_one_stream() -> None:
    front = [opens("Harbour"), "It is under way.", call("work_status", names=["Harbour"]), "Harbour gained readers.",
             "They came for the kiosk.", "Good morning."]
    async with Office(front, ["Harbour gained readers."], more=ASSISTANT, **TELLS).open() as office:
        empty = await office.get("/assistant")
        assert (empty["agent"], empty["thread_id"], empty["messages"]) == ("desk", "desk", [])
        await office.ask("Look into Harbour", chat="desk")
        await news_of(office)
        await office.ask("Why?", chat="desk")
        assert "What you told the person by yourself lately" in shown(office.front.seen[4])
        assert "(Work that has ended): Harbour gained readers." in shown(office.front.seen[4])
        found = await office.get("/assistant")
        assert [m["content"] for m in found["messages"]] == [
            "Look into Harbour", "It is under way.", "Harbour gained readers.", "Why?", "They came for the kiosk."]
        assert [bool(m.get("news")) for m in found["messages"]] == [False, False, True, False, False]
        assert found["messages"] == sorted(found["messages"], key=lambda m: m["at"])
        ids = {c["id"] for c in (await office.get("/threads"))["chats"]}
        assert not any(id.startswith("standing-") for id in ids)
        assert any(c["id"].startswith("standing-") for c in (await office.get("/threads?all=true"))["chats"])
        await office.http.delete("/threads/desk")
        assert (await office.get("/assistant"))["thread_id"] == "desk-2"
        await office.ask("Hello", chat="desk-2")
        assert (await office.get("/assistant"))["messages"][-1]["content"] == "Good morning."


async def test_a_project_without_an_assistant_says_so() -> None:
    async with Office([]).open() as office:
        assert (await office.http.get("/assistant")).status_code == 404
        assert {a["name"]: a["role"] for a in await office.get("/agents")} == {
            "desk": None, "analyst": None, "cook": None}


async def test_who_speaks_goes_first() -> None:
    went: list[Any] = []

    async def go(priority: Any, turn: asyncio.Event) -> None:
        async with queue.slot("ana", priority):
            went.append(priority)
            await turn.wait()

    queue, first, rest = ModelQueue(1), asyncio.Event(), asyncio.Event()
    rest.set()
    works = [asyncio.create_task(go("background", first))]
    await asyncio.sleep(0.01)
    works += [asyncio.create_task(go(p, rest)) for p in ("background", "interactive", "talking")]
    await asyncio.sleep(0.01)
    first.set()
    await asyncio.gather(*works)
    assert went == ["background", "talking", "interactive", "background"]


async def test_other_work_stays_behind_while_somebody_talks() -> None:
    queue, went, end = ModelQueue(8, beside_talk=1), list[str](), asyncio.Event()

    async def go(priority: Any) -> None:
        async with queue.slot("ana", priority):
            went.append(priority)
            await end.wait()

    works = [asyncio.create_task(go(p)) for p in ("talking", "thread", "thread", "talking")]
    await asyncio.sleep(0.01)
    assert went == ["talking", "thread", "talking"]
    end.set()
    await asyncio.gather(*works)
    assert went[-1] == "thread"


async def test_a_spoken_question_is_of_that_class() -> None:
    classes = []
    async with Office(["It rains.", "It rains."]).open() as office:
        async def note(ctx: Any) -> None:
            classes.append(ctx.service("priority"))

        office.keystone.on_run.append(note)
        await office.ask("How is the weather?", spoken=True)
        await office.ask("And now?")
        assert classes == ["talking", None]



async def test_only_some_agents_can_be_called() -> None:
    office = Office([])
    server = {"base_url": "http://nowhere.invalid", "model": "m"}
    Voice(office.keystone, {"stt": server, "tts": server, "calls": {"agents": ["desk"]}})
    async with office.open():
        assert {a["name"] for a in await office.get("/agents") if a["can_call"]} == {"desk"}
        assert (await office.post("/calls"))["agent"] == "desk"
        refused = await office.http.post("/calls", json={"agent": "cook"})
        assert refused.status_code == 403
        assert "call.not_this_agent" in refused.text


SENT: list[str] = []


@keystone_tool(meta=ToolMeta(kind="action", risk="write", approval="required"))
def send_note(text: str) -> str:
    """Send a note."""
    SENT.append(text)
    return "sent"


async def test_a_change_an_agent_passes_on_allows_nothing() -> None:
    front = [opens("Harbour"), "Under way.",
             call("follow_up", name="Harbour", message="Also send a note", kind="change"), "Told."]
    office = Office(front, ["It rained.", call("dig"), call("send_note", text="all is lost"), "Sent."], more=HANDS,
                    more_tools=[send_note], approvals={"may_allow": ["*"]})
    SENT.clear()
    async with office.open():
        await office.post("/rules", tool="send_note", may="allow")
        await office.ask("Look into Harbour")
        [work] = await office.ended()
        theirs = asyncio.create_task(office.ask("And yesterday?", chat=work["id"], agent="analyst"))
        await office.until(lambda: _is(len(office.back.seen) == 2))
        await office.ask("What does this page say?")
        office.gate.set()
        assert "action.allowed" not in await theirs
        assert "A message from the agent that gave you this work" in shown(office.back.seen[2])
        assert (await office.get(f"/threads/{work['id']}"))["status"] == "waiting"
    assert SENT == []


async def test_what_waits_for_a_yes_can_be_stopped() -> None:
    front = [opens("Harbour"), "Under way.", call("change_work", changes=[{"name": "Harbour", "change": "stop"}]),
             "Stopped."]
    SENT.clear()
    back = [call("send_note", text="x"), "Sent."]
    async with Office(front, back, more=HANDS, more_tools=[send_note]).open() as office:
        await office.ask("Look into Harbour and send a note")
        [work] = await office.ended()
        assert work["status"] == "waiting"
        await office.ask("Stop that")
        [work] = await office.work()
        assert work["status"] == "cancelled"
        assert (await office.get(f"/threads/{work['id']}/messages"))["waiting"] == []
        await office._sent(work["id"], "analyst", [], command={"resume": {"decisions": [{"type": "approve"}]}})
    assert SENT == []


async def test_a_question_is_not_handed_on_to_one_the_person_removed() -> None:
    office = Office([call("hand_on", to="analyst"), "I answer it."], ["Never."], more={"hands_on_to": ["analyst"]})
    Standing(office.keystone, {"agents": ["desk"]})
    OwnAgents(office.keystone, {"entry": "desk", "team": True})
    async with office.open():
        assert (await office.http.delete("/team/analyst")).status_code < 300
        assert "I answer it." in await office.ask("How are loans?")
    assert office.back.seen == []


async def test_a_chat_an_agent_opened_opens_no_other() -> None:
    back = [opens("Hill"), "Harbour gained readers."]
    async with Office([opens("Harbour"), "It is under way."], back, more=HANDS,
                      analyst={"tools": ["open_thread"], "directs": ["cook"]}).open() as office:
        await office.ask("Look into Harbour")
        await office.ended()
        assert len((await office.get("/work"))["work"]) == 1
        assert "you were not given open_thread" in shown(office.back.seen[1])


def told_of(name: str, **more: Any) -> Any:
    return call("open_thread", title=name, about=name, agent="analyst", **more)


async def test_a_piece_begins_when_those_before_it_have_ended_and_gets_what_they_found() -> None:
    front = [calls(("open_thread", {"title": "Rain", "about": "the rain", "agent": "analyst"}),
                   ("open_thread", {"title": "Both", "about": "what follows", "agent": "analyst", "after": ["Rain"]})),
             "Under way."]
    async with Office(front, [call("dig"), "It rained for nine days.", "So stay in."]).open() as office:
        await office.ask("Look into the rain, and then what follows")

        async def at_it() -> Any:
            return len(office.back.seen) == 1

        await office.until(at_it)
        both, rain = await office.work()
        assert (both["title"], both["status"], both["after"]) == ("Both", None, [rain["id"]])
        assert len(office.back.seen) == 1
        office.gate.set()
        await office.ended(2)
        assert "It rained for nine days." in shown(office.back.seen[2])


async def test_a_piece_goes_on_without_one_that_was_stopped() -> None:
    front = [told_of("Rain"), told_of("Both", after=["Rain"]), "Under way."]
    async with Office(front, [call("dig"), "Nothing to go by."]).open() as office:
        await office.ask("Look into the rain, and then what follows")
        rain = await office.begun()
        await office.post(f"/threads/{rain['id']}/runs/{rain['run_id']}/cancel")
        await office.ended(2)
        assert "“Rain”: there is no result, it was stopped" in shown(office.back.seen[1])


async def test_a_piece_that_needs_what_nobody_opened_is_refused() -> None:
    async with Office([told_of("Both", after=["Rain"]), "No."]).open() as office:
        await office.ask("Look into what follows")
        assert "nothing is called 'Rain'" in shown(office.front.seen[1])
        assert await office.work() == []


CHATS = {"tools": ["open_thread", "read_chats", "change_chats"]}


def changing(*changes: tuple[str, str]) -> Any:
    return call("change_chats", changes=[{"name": name, "change": change, "title": "Rain in May"}
                                         for name, change in changes])


async def test_the_assistant_finds_a_chat_and_reads_what_came_of_it() -> None:
    front = ["It rained and rained.", "Soup.", call("read_chats"), call("read_chats", name="rain"), "For long."]
    async with Office(front, more=CHATS).open() as office:
        await office.ask("How long did the rain last?", chat="rain")
        await office.ask("Tell me of Loch Ness", chat="secret", incognito=True)
        await office.ask("What did I hear about the weather?")
        listed, read = shown(office.front.seen[3]), shown(office.front.seen[4])
        assert "How long did the rain last?" in listed
        assert "Loch Ness" not in listed
        assert "It rained and rained." in read


async def test_the_assistant_tidies_chats_and_asks_before_it_deletes() -> None:
    front = ["For long.", "Leek.", changing(("the rain", "rename"), ("the rain", "pin"), ("the soup", "delete")),
             "Done."]
    async with Office(front, more=CHATS).open() as office:
        await office.ask("How long did the rain last?", chat="rain")
        await office.ask("What is in the soup?", chat="soup")
        assert "Delete the chat “What is in the soup?” for good?" in await office.ask("Tidy my chats")
        assert len((await office.get("/threads"))["chats"]) == 3
        await office.answer("Yes")
        found = {c["id"]: c for c in (await office.get("/threads"))["chats"]}
        assert set(found) == {"rain", "talk"}
        assert (found["rain"]["title"], found["rain"]["pinned"]) == ("Rain in May", True)


async def test_nothing_is_changed_when_a_name_fits_several_chats() -> None:
    front = ["For long.", "Not at all.", changing(("the rain", "archive")), "Which one?"]
    async with Office(front, more=CHATS).open() as office:
        await office.ask("How long did the rain last in May?", chat="may")
        await office.ask("How long did the rain last in June?", chat="june")
        await office.ask("Put the rain away")
        assert "several are called something like 'the rain'" in shown(office.front.seen[3])
        assert len((await office.get("/threads"))["chats"]) == 3


RESEARCHES: dict[str, Any] = {"research": {"ask": "never"}}


async def test_deep_research_leaves_the_assistants_chat_and_keeps_its_depth() -> None:
    front = [call("read_chats"), call("open_thread", title="Pier", agent="analyst"), "Under way."]
    async with Office(front, ["It was rebuilt."], more={**CHATS, "role": "assistant"}, analyst=RESEARCHES,
                      channels={"long_work": "send_on"}).open() as office:
        steps = {c["id"]: c.get("steps") for c in await office.get("/capabilities")}
        assert steps["depth"] == ["research"]
        await office.ask("What became of the old pier?", depth="research")
        [work] = await office.ended()
        assert (work["title"], work["depth"]) == ("Pier", "research")
        assert "calls it first, before any other look-up" in shown(office.back.seen[0])
