"""What keeps a person's sign-ins and passwords from the agent, and their yes to what they said it to."""

import importlib
import os
import sys
from pathlib import Path
from typing import Any, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

import keystone.computer.tools as computer_tools
from keystone.computer.computers import Computers
from keystone.computer.config import ComputerConfig
from keystone.computer.machine import DockerMachine, Machine
from keystone.core.principal import Principal
from keystone.core.run import RunContext

IMAGE = Path(computer_tools.__file__).parent / "image"


def opened(fd_path: str) -> str:
    """What /proc/self/fd says, on a machine without /proc."""
    if sys.platform != "darwin":
        return os.readlink(fd_path)
    import fcntl

    return fcntl.fcntl(int(fd_path.rsplit("/", 1)[1]), 50, bytes(1024)).rstrip(b"\0").decode()


@pytest.fixture
def browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    (tmp_path / "work" / "keystone" / "Downloads").mkdir(parents=True)
    monkeypatch.syspath_prepend(str(IMAGE))
    monkeypatch.setenv("KEYSTONE_SAVED", str(tmp_path / "work" / "keystone" / "Downloads"))
    sys.modules.pop("browser", None)
    made = importlib.import_module("browser")
    monkeypatch.setattr(made, "os", type("Os", (), {"readlink": staticmethod(opened), "fstat": os.fstat}))
    return made


def test_a_page_gets_files_of_the_work_folder_only(browser: Any, tmp_path: Path) -> None:
    work, cookies = tmp_path / "work" / "keystone", tmp_path / "agent" / "Cookies"
    cookies.parent.mkdir()
    cookies.write_text("signed in")
    (work / "report.pdf").write_text("a report")
    assert browser.given("report.pdf")["buffer"] == b"a report"
    (work / "link.pdf").symlink_to(cookies)
    with pytest.raises(browser.Refused):
        browser.given("link.pdf")
    work.rename(tmp_path / "work" / "old")
    work.symlink_to(tmp_path)  # the terminal's account owns the folder above, so it can do this
    with pytest.raises(browser.Refused):
        browser.given("agent/Cookies")


@pytest.mark.parametrize(("secret", "read"), [
    ('k{9"Qm\\z', '- textbox "PIN" [ref=e3]: "k{9\\"Qm\\\\z"'),
    ("it's: me", "- 'button \"it''s: me\" [ref=e4]'"),
    ("a  b{", '- text: "a b{"'),
    ("plain", "- textbox: plain"),
])
def test_a_password_is_hidden_however_the_page_writes_it(browser: Any, secret: str, read: str) -> None:
    assert any(one in read for one in browser.spellings(secret))


PAGE = '- button "Pay now" [ref=e1]\n- button "Next" [ref=e2]\n'


class Fake(Machine):
    id = "fake"

    def __init__(self) -> None:
        self.url, self.acted = "https://shop.example/", []  # type: ignore[var-annotated]

    def start(self) -> None:
        pass

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return command

    async def ask(self, what: str, *, seconds: float = 120, **fields: Any) -> dict[str, Any]:
        if what == "act":
            self.acted.append(fields["site"])
        return {"url": self.url, "title": "t", "text": PAGE, "tabs": [], "done": 1, "wrong": None}


async def click(ref: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, meanwhile: Any, answer: str,
                hand: str = "agent") -> tuple[Fake, Any]:
    """The agent clicks, the person is asked, something happens `meanwhile`, and they answer."""
    machine, computers = Fake(), Computers(ComputerConfig(), tmp_path)
    computers.make = lambda key, folder: machine
    ctx = RunContext(principal=Principal(user_id="ana"), thread_id="t")
    monkeypatch.setattr(computer_tools, "current", lambda runtime: ctx)
    tool: Any = next(t for t in computer_tools.computer_tools(computers, ["browser"], can_ask=True)
                     if t.name == "browser_act")
    computer = await computers.ready(ctx.principal, "t")
    computer.desk("t").page, computer.hand = PAGE, hand  # type: ignore[assignment]

    class State(TypedDict):
        out: str

    async def node(state: State) -> State:
        return {"out": (await tool.coroutine([computer_tools.PageStep(do="click", ref=ref)], None))[0]}

    graph = StateGraph(State).add_node("n", node).add_edge(START, "n").add_edge("n", END).compile(
        checkpointer=InMemorySaver())
    config: Any = {"configurable": {"thread_id": "1"}}
    assert "__interrupt__" in await graph.ainvoke({"out": ""}, config)
    meanwhile(machine, computer)
    await graph.ainvoke(Command(resume=answer), config)
    return machine, computer


async def test_a_yes_lets_the_click_through(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine, computer = await click("e2", tmp_path, monkeypatch, lambda m, c: None, "Yes")
    assert machine.acted == ["shop.example"]
    assert computer.allowed == {("t", "shop.example")}


async def test_a_yes_is_not_carried_to_another_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine, computer = await click("e2", tmp_path, monkeypatch,
                                    lambda m, c: setattr(m, "url", "https://bank.example/"), "Yes")
    assert machine.acted == []
    assert computer.allowed == set()


async def test_giving_the_computer_back_is_no_yes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine, _ = await click("e1", tmp_path, monkeypatch, lambda m, c: setattr(c, "hand", "agent"), "ok", "person")
    assert machine.acted == []


@pytest.mark.parametrize(("newest", "begun"), [("sha256:a", "start"), ("sha256:b", "run")])
def test_a_computer_takes_the_image_built_last(newest: str, begun: str, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    machine = DockerMachine("k", ComputerConfig(), tmp_path)
    done: list[str] = []

    def docker(*arguments: str) -> tuple[int, str]:
        done.append(arguments[0])
        return 0, {"inspect": f"false sha256:a {machine._made()}\n", "image": f"{newest}\n"}.get(arguments[0], "")

    monkeypatch.setattr(machine, "_docker", docker)
    monkeypatch.setattr(machine, "_ready", lambda: None)
    machine.start()
    assert done[-1] == begun
