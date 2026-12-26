"""Who deals with what asks for a human: the person, the agent when they say so, or the agent by itself."""

from pathlib import Path
from typing import Any, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

import keystone.computer.tools as computer_tools
from keystone.computer.computers import Computers
from keystone.computer.config import OWN_CHOICES, ComputerConfig, OwnChoices
from keystone.computer.machine import Machine
from keystone.core.principal import Principal
from keystone.core.run import RunContext

PAGE = '- button "Next" [ref=e2]\n- iframe [ref=e3]:\n  - checkbox "I am human" [ref=f1e2]\n'
SITE = "shop.example"


class Captcha(Machine):
    """A page with a captcha, whose hand leaves it alone unless it is told that it may touch it."""

    id = "fake"

    def __init__(self) -> None:
        self.touched, self.there = 0, True

    def start(self) -> None:
        pass

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return command

    async def ask(self, what: str, *, seconds: float = 120, **fields: Any) -> dict[str, Any]:
        on_it = any(s.get("ref") == "f1e2" or s.get("x") for s in fields.get("steps", ()))
        if what == "where":
            return {"url": f"https://{SITE}/", "captcha": on_it and self.there}
        blocked = on_it and self.there and not fields.get("captcha")
        self.touched += on_it and not blocked
        found = {"url": f"https://{SITE}/", "title": "t", "text": PAGE, "tabs": [], "captcha": self.there,
                 "done": 0 if blocked else 1, "wrong": "a captcha asks for a human there" if blocked else None}
        return found | ({"picture": "", "hit": []} if what == "point" else {})


class Desk:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, captchas: Any, **config: Any) -> None:
        self.machine = Captcha()
        self.computers = Computers(ComputerConfig(captchas=captchas, act_on=[SITE], **config), tmp_path)
        self.computers.make = lambda key, folder: self.machine
        self.ctx = RunContext(principal=Principal(user_id="ana"), thread_id="t")
        monkeypatch.setattr(computer_tools, "current", lambda runtime: self.ctx)
        self.turn = 0

    async def use(self, name: str, steps: list[Any], *answers: str) -> tuple[str, list[str]]:
        """What the agent is told when it uses a tool, and what the person was asked meanwhile."""
        tools = computer_tools.computer_tools(self.computers, ["browser", "screen"], can_ask=True)
        tool: Any = next(t for t in tools if t.name == name)
        (await self.computers.ready(self.ctx.principal, "t")).desk(self.ctx.thread_id).page = PAGE

        class State(TypedDict):
            out: str

        async def node(state: State) -> State:
            return {"out": (await tool.coroutine(steps, None))[0]}

        graph = StateGraph(State).add_node("n", node).add_edge(START, "n").add_edge("n", END).compile(
            checkpointer=InMemorySaver())
        self.turn += 1
        config: Any = {"configurable": {"thread_id": str(self.turn)}}
        found, questions = await graph.ainvoke({"out": ""}, config), []
        for answer in answers:
            questions.append(found["__interrupt__"][0].value["question"])
            found = await graph.ainvoke(Command(resume=answer), config)
        assert "__interrupt__" not in found
        return found["out"], questions

    async def tick(self, *answers: str) -> tuple[str, list[str]]:
        return await self.use("browser_act", [computer_tools.PageStep(do="click", ref="f1e2")], *answers)


async def test_a_captcha_is_the_persons_unless_said_otherwise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "person")
    said, _ = await desk.tick()
    assert "hand_over" in said
    said, _ = await desk.use("screen_act", [computer_tools.ScreenStep(do="click", x=500, y=500)], "Yes")
    assert "hand_over" in said
    assert desk.machine.touched == 0
    assert ComputerConfig().captchas == "person"


async def test_other_steps_of_such_a_page_go_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said, _ = await Desk(tmp_path, monkeypatch, "person").use(
        "browser_act", [computer_tools.PageStep(do="click", ref="e2")])
    assert "the page as it is now" in said
    assert "hand_over" in said


async def test_the_person_may_let_the_agent_try(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "ask")
    _, questions = await desk.tick("Yes")
    assert "asks for a human" in questions[0]
    assert desk.machine.touched == 1
    await desk.tick()
    assert desk.machine.touched == 2, "the yes is to getting through, which may take several steps"


async def test_a_no_leaves_it_to_the_person(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "ask")
    said, _ = await desk.tick("No")
    assert "hand_over" in said
    assert desk.machine.touched == 0


async def test_a_yes_to_the_screen_is_none_to_a_captcha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "ask")
    click = [computer_tools.ScreenStep(do="click", x=500, y=500)]
    await desk.use("screen_act", click, "Yes")
    assert desk.machine.touched == 0
    _, questions = await desk.use("screen_act", click, "Yes")
    assert "asks for a human" in questions[0]
    assert desk.machine.touched == 1


async def test_an_agent_that_may_try_gives_up_in_the_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "agent")
    for _ in range(computer_tools.CAPTCHA_TRIES):
        await desk.tick()
    said, _ = await desk.tick()
    assert desk.machine.touched == computer_tools.CAPTCHA_TRIES
    assert "hand_over" in said


async def test_the_person_is_told_what_the_computer_is_handed_over_for(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "person")
    tools = computer_tools.computer_tools(desk.computers, ["browser"], can_ask=True)
    hand_over: Any = next(t for t in tools if t.name == "hand_over")

    class State(TypedDict):
        out: str

    async def node(state: State) -> State:
        return {"out": (await hand_over.coroutine("Please sign in.", None, "sign_in"))[0]}

    graph = StateGraph(State).add_node("n", node).add_edge(START, "n").add_edge("n", END).compile(
        checkpointer=InMemorySaver())
    found = await graph.ainvoke({"out": ""}, {"configurable": {"thread_id": "wall"}})
    assert found["__interrupt__"][0].value["wall"] == {"wants": "sign_in", "url": f"https://{SITE}/", "site": SITE}


async def test_the_person_s_own_choice_counts_over_the_project_s(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "agent")
    desk.ctx.services[OWN_CHOICES] = OwnChoices("person")
    said, _ = await desk.tick()
    assert "hand_over" in said
    assert desk.machine.touched == 0
    desk.ctx.services[OWN_CHOICES] = OwnChoices("agent")
    await desk.tick()
    assert desk.machine.touched == 1


async def test_a_site_the_person_closed_is_neither_used_nor_shown(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "agent")
    desk.ctx.services[OWN_CHOICES] = OwnChoices("agent", trusted=[SITE], closed=[SITE])
    look: Any = next(t for t in computer_tools.computer_tools(desk.computers, ["browser", "screen"], can_ask=True)
                     if t.name == "browser_look")
    said, _ = await desk.tick()
    assert "closed shop.example to their agents" in said
    assert desk.machine.touched == 0
    said = (await look.coroutine(None))[0]
    assert "closed shop.example to their agents" in said
    assert "I am human" not in said


def test_a_site_the_person_trusts_is_added_to_the_project_s() -> None:
    own = OwnChoices("ask", trusted=["wiki.example"]).over(ComputerConfig(act_on=[SITE]))
    assert own.act_on == [SITE, "wiki.example"]
    assert own.captchas == "ask"
