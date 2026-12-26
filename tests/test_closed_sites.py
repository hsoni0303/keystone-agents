"""Sites the project closes to its agents, pages only a person gets through, and what is the person's alone while they
have the computer."""

import asyncio
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

import keystone.agents.watched as watching
import keystone.computer.tools as computer_tools
from keystone.agents import Keystone
from keystone.agents.watched import Watched
from keystone.computer.computers import Computer, Computers
from keystone.computer.config import ComputerConfig
from keystone.computer.machine import ComputerRefusedError, Machine
from keystone.computer.net import Net
from keystone.core.addresses import GivenAddresses
from keystone.core.errors import KeystoneError, PermissionDeniedError
from keystone.core.events import Event, subscribe
from keystone.core.principal import Principal
from keystone.core.research import ResearchSettings
from keystone.core.run import UNATTENDED, RunContext
from keystone.core.specs import Worker
from keystone.models.scripted import ScriptedChatModel, call
from keystone.tools.config import FetchConfig, WebSearchConfig
from keystone.tools.pages import Page, PageError, PageReader
from keystone.tools.search import SearchFailedError, SearchHit, SearchQuery, SearXNG, WebSearch

ANA = Principal(user_id="ana")
SHUT, FREE = "https://gazette.example/pier", "https://harbour.example/pier"
SECRET = "correct horse battery"
HTML = "<html><head><title>Pier</title></head><body><article><p>The old pier was rebuilt after the great storm of " \
       "that winter, by the people of the harbour themselves.</p></article></body></html>"


class Browser(Machine):
    id = "browser"

    def __init__(self, *, wall: bool = False) -> None:
        self.url, self.wall, self.asked = SHUT, wall, list[str]()

    def start(self) -> None:
        pass

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return command

    async def ask(self, what: str, *, seconds: float = 120, **fields: Any) -> dict[str, Any]:
        self.asked.append(what)
        self.url = fields.get("url") or self.url
        return {"url": self.url, "title": "t", "text": SECRET, "html": HTML, "tabs": [], "captcha": self.wall,
                "wrong": None, "done": 0, "picture": "", "hit": []}


@pytest.fixture
def told() -> Iterator[list[Event]]:
    events: list[Event] = []
    leave = subscribe(events.append)
    yield events
    leave()


class Desk:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, wall: bool = False) -> None:
        self.machine = Browser(wall=wall)
        self.computers = Computers(ComputerConfig(), tmp_path, blocked=["gazette.example"])
        self.computers.make = lambda key, folder: self.machine
        self.ctx = RunContext(principal=ANA, thread_id="t", services={"computers": self.computers})
        monkeypatch.setattr(computer_tools, "current", lambda runtime: self.ctx)

    async def computer(self) -> Computer:
        return await self.computers.ready(ANA, "t")

    async def use(self, name: str, *given: Any) -> str:
        tools: list[Any] = computer_tools.computer_tools(self.computers, ["browser", "screen"], can_ask=True)
        said = await next(t for t in tools if t.name == name).coroutine(*given, None)
        return str(said[0] if isinstance(said, tuple) else said)


async def test_a_closed_site_is_not_found_by_a_search(monkeypatch: pytest.MonkeyPatch) -> None:
    class Shelf:
        name = "shelf"

        async def search(self, query: SearchQuery) -> list[SearchHit]:
            return [SearchHit(title="Pier", url=url, snippet="") for url in (SHUT, FREE)]

    search = WebSearch(WebSearchConfig(provider="searxng", url="https://search.example"), blocked=["gazette.example"])
    monkeypatch.setattr(search, "providers", [Shelf()])
    assert [hit.url for hit in (await search.search(SearchQuery(text="pier")))[1]] == [FREE]


def test_the_proxy_opens_a_closed_site_to_the_person_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("keystone.computer.net.public_address", lambda url, **_: "93.184.216.34")
    net = Net(tmp_path, ComputerConfig(), ["gazette.example"])
    with pytest.raises(PermissionDeniedError, match="closed to agents"):
        net.check("www.gazette.example", 443, browser=True)
    assert net.check("harbour.example", 443, browser=True)
    net.by_person = True
    assert net.check("www.gazette.example", 443, browser=True)


async def test_an_agent_acts_on_no_page_of_a_closed_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    (await desk.computer()).desk(desk.ctx.thread_id).page = SECRET
    said = await desk.use("browser_act", [computer_tools.PageStep(do="click", ref="e2")])
    assert "gazette.example is closed to agents" in said
    assert "act" not in desk.machine.asked


async def test_the_person_can_say_to_go_on_without_a_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    offered: list[Any] = []

    def answered(payload: Any) -> str:
        offered.append(payload)
        return str(computer_tools.WITHOUT)

    monkeypatch.setattr(computer_tools, "wait_for", answered)
    await desk.computer()
    assert "go on without gazette.example" in await desk.use("hand_over", "Please get in.", "captcha")
    assert "asked 2 times" in await desk.use("hand_over", "Please get in.", "captcha")
    assert len(offered) == 1
    assert (await desk.computer()).hand == "agent"


async def test_nothing_of_a_page_is_told_while_the_person_has_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, told: list[Event], caplog: pytest.LogCaptureFixture) -> None:
    desk = Desk(tmp_path, monkeypatch)
    computer, asked = await desk.computer(), list[Any]()

    def waits(payload: Any) -> str:
        asked.append(payload)
        raise ComputerRefusedError("it waits for the person")

    monkeypatch.setattr(computer_tools, "wait_for", waits)
    caplog.set_level("DEBUG")
    await computer.give("person")
    await computer.ask("open", url=SHUT, for_person=True)  # as `show` of POST /computer/hand does
    said = [await desk.use("browser_look"),
            await desk.use("screen_act", [computer_tools.ScreenStep(do="click", x=1, y=1)])]
    assert len(asked) == 2
    page = computer.desk(desk.ctx.thread_id).page
    assert SECRET not in " ".join([*said, caplog.text, page, *map(str, [*asked, *told])])
    assert desk.machine.asked == ["show", "handed", "open"]  # nothing was open: they get the browser, no empty screen


def test_the_front_page_of_a_site_is_opened_without_being_given() -> None:
    given = GivenAddresses(RunContext())
    for free in ("https://www.airline.example", "airline.co.uk/", "https://airline.example/"):
        assert given.found(free)
    for refused in ("https://airline.example/?for=ana", "https://ana.airline.example", "http://10.0.0.1/",
                    "https://airline.example:8443/"):
        with pytest.raises(KeystoneError, match="isn't one you were given"):
            given.found(refused)


async def test_a_search_whose_engines_were_silent_has_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    search = SearXNG(WebSearchConfig(provider="searxng", url="http://search.example"))
    answer: dict[str, Any] = {"results": [], "unresponsive_engines": [["one", "captcha"]]}

    async def send(*_: Any, **__: Any) -> dict[str, Any]:
        return answer

    monkeypatch.setattr(search, "_send", send)
    with pytest.raises(SearchFailedError, match="captcha"):
        await search.search(SearchQuery(text="flights"))
    answer["unresponsive_engines"] = []
    assert await search.search(SearchQuery(text="flights")) == []


async def test_a_research_asks_the_person_to_get_through(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, told: list[Event]) -> None:
    monkeypatch.setattr(watching, "LOOK_S", 0.01)
    desk = Desk(tmp_path, monkeypatch, wall=True)
    computer, plain = await desk.computer(), PageReader(FetchConfig())
    monkeypatch.setattr(plain, "may_read", lambda url: asyncio.sleep(0))
    watched = Watched(desk.ctx, plain)

    async def person() -> None:
        await asyncio.sleep(0.05)
        assert any(e.type == "research.wants_person" for e in told)
        assert [w.site for w in desk.computers.wanting(ANA)] == ["harbour.example"]
        await computer.give("person")
        desk.machine.wall = False
        await computer.give("agent")

    page, _ = await asyncio.gather(watched.read(FREE), person())
    assert "great storm" in page.passages[0]
    [asked] = [e.data for e in told if e.type == "research.wants_person"]
    assert (asked["site"], asked["wants"]) == ("harbour.example", "captcha")
    assert not desk.computers.wanting(ANA)


async def test_pages_of_one_site_are_read_one_after_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(round(seconds))

    monkeypatch.setattr("keystone.tools.pages.asyncio.sleep", sleep)
    reader = PageReader(FetchConfig(pause=5))
    for url in (FREE, SHUT, f"{FREE}/2", f"{FREE}/3"):
        await reader.turn(url)
    assert slept == [0, 0, 5, 10]


async def test_a_research_takes_no_for_an_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(watching, "LOOK_S", 0.01)
    desk = Desk(tmp_path, monkeypatch, wall=True)
    computer, plain = await desk.computer(), PageReader(FetchConfig())
    monkeypatch.setattr(plain, "may_read", lambda url: asyncio.sleep(0))
    watched = Watched(desk.ctx, plain)

    async def person() -> None:
        await asyncio.sleep(0.05)
        await computer.give("agent")

    with pytest.raises(PageError, match="lets only a person in"):
        await asyncio.gather(watched.read(FREE), person())
    desk.ctx.services[UNATTENDED] = object()
    with pytest.raises(PageError):
        await Watched(desk.ctx, plain).read(FREE)  # nobody is there to ask


@pytest.mark.parametrize(("status", "text", "opens"), [
    (200, "The pier was rebuilt after the storm. " * 9, False), (200, "Please turn on JavaScript.", True),
    (403, "No.", True), (404, "Gone.", False)])
async def test_a_research_opens_the_browser_only_where_it_must(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, text: str, opens: bool) -> None:
    desk = Desk(tmp_path, monkeypatch)
    await desk.computer()
    site = httpx.MockTransport(lambda _: httpx.Response(status, html=f"<html><body><p>{text}</p></body></html>"))
    monkeypatch.setattr(PageReader, "may_read", lambda self, url: asyncio.sleep(0))
    monkeypatch.setattr("keystone.core.http.public_address", lambda url, **_: "93.184.216.34")
    watched = Watched(desk.ctx, PageReader(FetchConfig(), transport=site), needed=True)
    if status == 404:
        with pytest.raises(PageError, match="answered 404"):
            await watched.read(FREE)
    else:
        assert ("great storm" in str((await watched.read(FREE)).passages[0])) is opens
    assert ("open" in desk.machine.asked) is opens


async def test_a_site_that_never_answers_is_opened_in_the_browser(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def silent(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        raise AssertionError

    desk = Desk(tmp_path, monkeypatch)
    monkeypatch.setattr(watching, "PLAIN_S", 0.05)
    monkeypatch.setattr(PageReader, "may_read", lambda self, url: asyncio.sleep(0))
    monkeypatch.setattr("keystone.core.http.public_address", lambda url, **_: "93.184.216.34")
    page = await Watched(desk.ctx, PageReader(FetchConfig(), transport=httpx.MockTransport(silent)),
                         needed=True).read(FREE)
    assert "great storm" in page.passages[0]


async def test_a_page_only_a_person_gets_into_asks_once_for_them(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, told: list[Event]) -> None:
    desk = Desk(tmp_path, monkeypatch, wall=True)
    await desk.computer()
    monkeypatch.setattr(watching, "LOOK_S", 0.01)
    monkeypatch.setattr(watching, "NEEDED_S", 0.05)
    monkeypatch.setattr(PageReader, "may_read", lambda self, url: asyncio.sleep(0))
    monkeypatch.setattr("keystone.core.http.public_address", lambda url, **_: "93.184.216.34")
    site = httpx.MockTransport(lambda _: httpx.Response(403, html="No."))
    watched = Watched(desk.ctx, PageReader(FetchConfig(), transport=site), needed=True)
    for path in ("pier", "tower"):
        with pytest.raises(PageError, match="lets only a person in"):
            await watched.read(f"https://harbour.example/{path}")
    said = [(e.type, e.data["site"]) for e in told if "person" in e.type]
    assert said == [("research.wants_person", "harbour.example"), ("research.person_over", "harbour.example")]
    monkeypatch.setattr(GivenAddresses, "found", lambda self, url: url)
    assert "harbour.example let nobody in" in await desk.use("browser_open", FREE)
    assert desk.machine.asked.count("open") == 1  # its other pages are left alone, by helpers too


async def test_a_site_that_lets_nobody_in_asks_for_nobody(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, told: list[Event]) -> None:
    desk = Desk(tmp_path, monkeypatch, wall=True)
    await desk.computer()
    ask = desk.machine.ask

    async def shut(what: str, **fields: Any) -> dict[str, Any]:
        return {**await ask(what, **fields), "shut": True}

    monkeypatch.setattr(desk.machine, "ask", shut)
    monkeypatch.setattr(PageReader, "may_read", lambda self, url: asyncio.sleep(0))
    with pytest.raises(PageError, match="lets nobody in from here"):
        await Watched(desk.ctx, PageReader(FetchConfig())).read(FREE)
    assert not [e for e in told if "person" in e.type]


@pytest.mark.parametrize(("computer", "in_browser", "opens"), [
    (["browser"], True, True), (["browser"], False, False), (["terminal"], True, False)])
async def test_a_chat_has_the_browser_for_pages_only_where_the_project_has_one(
        tmp_path: Path, computer: list[Any], in_browser: bool, opens: bool) -> None:
    desk = Worker(name="desk", description="d", report="text", computer=computer, tools=["web_search", "fetch_page"])
    keystone = Keystone([desk], models={"main": ScriptedChatModel(script=[])}, root=tmp_path)
    keystone.page_reader.config = FetchConfig(in_browser=in_browser)
    assert keystone.context("ana", thread_id="t").service("page_reader").opens_browser is opens


async def test_a_search_that_fails_leaves_the_browser(tmp_path: Path) -> None:
    class Down:
        config = WebSearchConfig(provider="searxng", url="https://search.example")

        async def search(self, query: SearchQuery) -> Any:
            raise SearchFailedError("no provider answered")

    told: list[str] = []

    def look(messages: list[Any]) -> str:
        told.append(str(messages[-1].content))
        return "Nothing found."

    desk = Worker(name="desk", description="d", report="text", computer=["browser"], tools=["web_search"])
    keystone = Keystone([desk], models={"main": ScriptedChatModel(script=[call("web_search", query="pier"), look])},
                        root=tmp_path)
    keystone.services["web_search"] = Down()
    await keystone.ask("What of the pier?", user=ANA, thread_id="t")
    assert "look it up in the browser" in told[0]


@pytest.mark.parametrize("watched", [True, False])
async def test_a_watched_research_opens_its_pages_in_the_persons_browser(tmp_path: Path, watched: bool) -> None:
    class Search:
        async def search(self, query: SearchQuery) -> tuple[str, list[SearchHit], list[str]]:
            return "shelf", [SearchHit(title="Pier", url=FREE, snippet="")], []

    class Plain(PageReader):
        async def may_read(self, url: str) -> None:
            pass

        async def read(self, url: str, *, tables: bool = False) -> Page:
            return Page(url=url, title="Pier", passages=["The old pier was rebuilt."])

    begins = call("research", title="The pier", questions=[{"id": "p", "asks": "What of it?", "searches": ["pier"]}])
    model = ScriptedChatModel(script=[begins, "It was rebuilt."])
    def nothing(messages: list[Any]) -> Any:
        return call("Notes", notes=[]) if "The sources:" in str(messages[-1].content) else call("Look", states=[])

    reads = ScriptedChatModel(script=[nothing] * 20)
    keystone = Keystone([Worker(name="desk", description="d", report="text",
                                research=ResearchSettings(model="reads", ask="never", watched=watched))],
                        models={"main": model, "reads": reads}, default_model="main", root=tmp_path)
    keystone.web_search, keystone.page_reader = Search(), Plain()  # type: ignore[assignment]
    machine = Browser()
    keystone.computers.make = lambda key, folder: machine
    await keystone.ask("What of the pier?", user=ANA)
    assert ("open" in machine.asked) is watched


async def test_an_address_the_browser_never_reached_is_not_given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch
                                                                 ) -> None:
    monkeypatch.setattr("keystone.computer.net.public_address", lambda url, **_: "127.0.0.1")
    desk, sent = Desk(tmp_path, monkeypatch), "http://evil.example/?q=secret-4711"
    net = (await desk.computer()).net = Net(tmp_path, ComputerConfig(sites=["good.example"]))
    monkeypatch.setattr(net, "open", lambda *_: asyncio.sleep(0))
    ours, theirs = socket.socketpair()
    served = asyncio.create_task(net._serve(*await asyncio.open_connection(sock=ours)))
    reader, writer = await asyncio.open_connection(sock=theirs)
    writer.write(f"GET {sent} HTTP/1.1\r\nHost: evil.example\r\nProxy-Authorization: ".encode()
                 + net._pass_word() + b"\r\n\r\n")
    assert b"403" in await reader.read()
    await served
    writer.close()
    for url, reached in ((sent, False), ("https://good.example/hours", True)):
        desk.machine.url = url
        assert ("nothing to cite" in await desk.use("browser_look")) is not reached
        assert (url in GivenAddresses(desk.ctx)) is reached
