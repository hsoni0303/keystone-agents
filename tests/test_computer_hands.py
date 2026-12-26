"""The computer changes hands: what the person does there is not the agent's to see, and nobody loses theirs to someone
else while they use it. And its way to the network where no socket can be shared."""

import asyncio
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from keystone.computer import tools
from keystone.computer.computers import LEFT_ALONE_S, Computers
from keystone.computer.config import ComputerConfig
from keystone.computer.image.link import WINDOW, Link
from keystone.computer.machine import ComputerRefusedError, DockerMachine, Machine
from keystone.computer.tools import computer_tools
from keystone.computer.watching import ClientSays
from keystone.core.events import Event, subscribe
from keystone.core.principal import Principal
from keystone.core.run import RunContext

ANA, BEN = Principal(user_id="ana"), Principal(user_id="ben")
KEY, POINTER, LOOK = b"\x04" + bytes(7), b"\x05" + bytes(5), b"\x03" + bytes(9)


class Told(Machine):
    id = "told"

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.hands: list[str] = []
        self.meanwhile: Any = None
        self.told: dict[Any, str] = {}

    def start(self) -> None:
        pass

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return command

    def handed(self, to: Any) -> None:
        self.hands.append(to)

    async def ask(self, what: str, *, seconds: float = 120, **fields: Any) -> dict[str, Any]:
        self.asked.append(what)
        if self.meanwhile is not None:
            meanwhile, self.meanwhile = self.meanwhile, None
            await meanwhile()
        text = self.told.get(fields.get("who"), "secret things")
        return {"url": "https://a.example/", "text": text} if what in ("look", "open") else {}


@pytest.fixture
def computers(tmp_path: Path) -> Computers:
    made = Computers(ComputerConfig(most=1), tmp_path)
    made.make = lambda key, folder: Told()
    return made


async def test_an_agent_sees_nothing_while_the_person_has_it(computers: Computers) -> None:
    computer = await computers.ready(ANA, "t")
    await computer.give("person")
    with pytest.raises(ComputerRefusedError):
        await computer.ask("look")
    assert (await computer.ask("look", for_person=True))["text"]
    await computer.give("agent")
    assert (await computer.ask("look"))["text"]
    machine: Any = computer.machine
    assert machine.hands == ["person", "agent"]


async def test_what_was_asked_before_the_person_took_it_is_not_told(computers: Computers) -> None:
    computer = await computers.ready(ANA, "t")
    machine: Any = computer.machine

    async def taken() -> None:
        computer.hand, computer.turns = "person", computer.turns + 1

    machine.meanwhile = taken
    with pytest.raises(ComputerRefusedError):
        await computer.desk("t").ask("look")
    assert computer.desk("t").page == ""


async def test_a_computer_used_a_moment_ago_is_taken_from_nobody(computers: Computers) -> None:
    computer = await computers.ready(ANA, "t")
    with pytest.raises(ComputerRefusedError):
        await computers.ready(BEN, "t")
    computer.used -= LEFT_ALONE_S + 1
    assert (await computers.ready(BEN, "t")).running
    assert not computer.running


async def test_the_screen_shows_something_once_a_page_is_open(computers: Computers) -> None:
    computer = await computers.ready(ANA, "t")
    assert not computer.shows
    await computer.ask("open", url="https://a.example/")
    assert computer.shows


def test_only_looking_is_no_use() -> None:
    says = ClientSays(_opened=3)
    says.take(LOOK, may_act=True)
    says.take(KEY + POINTER, may_act=False)
    assert not says.acted
    says.take(KEY, may_act=True)
    assert says.acted


def test_a_person_may_sign_in_on_the_page_itself(computers: Computers) -> None:
    def named() -> list[str]:
        return [t.name for t in computer_tools(computers, ["browser"], can_ask=True)]

    assert "browser_ask_secret" in named()
    computers.config = ComputerConfig(signs_in="person")
    assert "browser_ask_secret" not in named()
    assert "hand_over" in named()


async def test_where_nobody_signs_in_the_person_is_not_asked_to(computers: Computers, monkeypatch: pytest.MonkeyPatch
                                                                ) -> None:
    ctx, told = RunContext(principal=ANA, thread_id="t"), list[Event]()
    monkeypatch.setattr(tools, "current", lambda runtime: ctx)
    computers.config = ComputerConfig(signs_in="never")
    made: dict[str, Any] = {t.name: t for t in computer_tools(computers, ["browser"], can_ask=True)}
    assert "browser_ask_secret" not in made
    said, _ = await made["hand_over"].coroutine(why="Sign in", runtime=None, wants="sign_in")
    assert "Nobody signs in here" in said
    leave = subscribe(told.append)
    await made["browser_open"].coroutine(url="https://a.example/page", runtime=SimpleNamespace(state={"messages": []}))
    leave()
    assert [(e.name, e.data["site"]) for e in told] == [("keystone.computer.not_opened", "a.example")]


def test_a_container_elsewhere_shares_no_folder(tmp_path: Path) -> None:
    machine = DockerMachine("k", ComputerConfig(), tmp_path)
    machine.linked = True
    assert str(tmp_path) not in " ".join(machine.command())
    machine.linked = False
    assert str(tmp_path) in " ".join(machine.command())


async def test_many_connections_share_one_pipe() -> None:
    near, far = socket.socketpair()
    ways: list[Link] = []

    async def echoes(id: int) -> None:
        ours, theirs = socket.socketpair()
        reader, writer = await asyncio.open_connection(sock=ours)

        async def echo() -> None:
            while data := await reader.read(65_536):
                writer.write(data)
                await writer.drain()

        echoing = asyncio.create_task(echo())
        await ways[1].carry(id, *await asyncio.open_connection(sock=theirs))
        echoing.cancel()

    ways.append(Link(*await asyncio.open_connection(sock=near)))
    ways.append(Link(*await asyncio.open_connection(sock=far), echoes))
    running = [asyncio.create_task(way.run()) for way in ways]

    async def talks(n: int) -> bool:
        ours, theirs = socket.socketpair()
        reader, writer = await asyncio.open_connection(sock=ours)
        carrying = asyncio.create_task(ways[0].begin(*await asyncio.open_connection(sock=theirs)))
        said = bytes([n]) * (2 * WINDOW + n)
        writer.write(said)
        async with asyncio.timeout(20):
            back = await reader.readexactly(len(said))
        writer.close()
        await carrying
        return back == said

    silent = socket.socketpair()
    stuck = asyncio.create_task(ways[0].begin(*await asyncio.open_connection(sock=silent[1])))
    assert all(await asyncio.gather(*(talks(n) for n in range(1, 6))))
    for task in (stuck, *running):
        task.cancel()
    await asyncio.gather(stuck, *running, return_exceptions=True)


async def test_each_chat_has_a_page_of_its_own(computers: Computers) -> None:
    computer = await computers.ready(ANA, "t")
    one, two = computer.desk("t"), computer.desk("u")
    machine: Any = computer.machine
    machine.told = {"t": "- button \"Buy\" [ref=e1]", "u": "- link \"News\" [ref=e1]"}
    await asyncio.gather(one.ask("look"), two.ask("look"))
    assert (one.element("e1"), two.element("e1")) == (("button", "Buy"), ("link", "News"))
    await computers.forget("u")
    assert list(computer.desks) == ["t"]
    assert machine.asked[-1] == "leave"
