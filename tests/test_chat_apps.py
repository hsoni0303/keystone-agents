"""Questions, approvals and files that come from a chat app, and how Telegram is spoken to."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from langchain_core.tools import tool

from keystone.agents import Keystone
from keystone.chat_apps import ChatApps, Incoming, SentFile
from keystone.chat_apps import telegram as telegram_module
from keystone.chat_apps.config import AppConfig
from keystone.chat_apps.telegram import Telegram, as_html
from keystone.core.chat_apps import ChatAppError
from keystone.core.principal import Principal, kept_person
from keystone.core.specs import WorkerSpec
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app
from keystone.server.chat_apps import reading, talk
from keystone.server.config import ServerConfig
from keystone.testing.serving import running

DEV = Principal(user_id="dev")


class App:
    """A chat app that remembers what it was told to send."""

    polls = False

    def __init__(self) -> None:
        self.sent: list[tuple[str, list[Any]]] = []
        self.notes: list[str] = []

    async def open(self) -> None: ...
    async def working(self, account: str) -> None: ...
    async def updates(self, after: str | None) -> tuple[list[Incoming], str | None]:
        return [], after

    def received(self, headers: Any, body: bytes) -> list[Incoming]:
        return []

    async def send(self, account: str, text: str, choices: Any = ()) -> None:
        self.sent.append((text, list(choices)))

    async def send_file(self, account: str, path: Any, title: str) -> bool:
        return True

    async def send_voice(self, account: str, sound: bytes) -> None: ...

    async def fetch(self, file: SentFile, most: int) -> bytes:
        return file.name.encode()

    async def settle(self, pressed: Incoming, note: str) -> None:
        self.notes.append(note)

    async def leave(self, chat: str, note: str) -> None: ...

    async def link_address(self, code: str) -> str | None:
        return None

    async def until(self, holds: Callable[[], bool]) -> None:
        async with asyncio.timeout(3):
            while not holds():  # noqa: ASYNC110
                await asyncio.sleep(0.02)


class Desk:
    def __init__(self, script: list[Any], **limits: Any) -> None:
        self.done: list[str] = []

        @tool
        def send_letter(to: str) -> str:
            """Send a letter."""
            self.done.append(to)
            return "sent"

        spec = WorkerSpec.model_validate({"name": "desk", "kind": "worker", "description": "d", "report": "text",
                                          "tools": [with_meta(send_letter, risk="write"), "read_attachment"]})
        self.model, self.app = ScriptedChatModel(script=script), App()
        self.keystone = Keystone([spec], models={"main": self.model})
        ChatApps(self.keystone, {}, apps={"chat": self.app})
        self.server = create_app(self.keystone, ServerConfig.model_validate({"limits": limits, "title_model": "off"}))
        self.count = 0

    async def link(self) -> None:
        apps = self.keystone.services["chat_apps"]
        store = await apps.store()
        await store.add(talk.Link(app="chat", account="7", owner=DEV.hashed_id(), person=kept_person(DEV)))

    async def says(self, *said: Incoming) -> None:
        await self.server.state.chat_apps.handled("chat", said)

    def message(self, text: str = "", **more: Any) -> Incoming:
        self.count += 1
        return Incoming(id=str(self.count), account="7", chat="7", text=text, **more)


@pytest.fixture
async def desk(request: pytest.FixtureRequest) -> AsyncIterator[Desk]:
    script, limits = request.param
    made = Desk(script, **limits)
    async with running(made.server):
        await made.link()
        yield made


@pytest.mark.parametrize("desk", [([call("send_letter", to="Ann"), "Sent."], {})], indirect=True)
async def test_an_approval_can_be_given_after_a_new_chat_began(desk: Desk) -> None:
    await desk.says(desk.message("write to Ann"))
    await desk.app.until(lambda: any(choices for _, choices in desk.app.sent))
    approve = next(choices for _, choices in desk.app.sent if choices)[0]
    assert len(approve.data) <= 64
    await desk.says(desk.message("/new"))
    await desk.says(desk.message(pressed=approve.data))
    await desk.app.until(lambda: any("Sent." in text for text, _ in desk.app.sent))
    assert desk.done == ["Ann"]
    assert desk.app.notes == ["Approved"]


@pytest.mark.parametrize("desk", [(["Hello.", "Again."], {"requests_per_minute": 1})], indirect=True)
async def test_messages_count_as_requests(desk: Desk) -> None:
    await desk.says(desk.message("first"))
    await desk.app.until(lambda: any("Hello." in text for text, _ in desk.app.sent))
    await desk.says(desk.message("second"))
    assert "requests a minute" in desk.app.sent[-1][0]


@pytest.mark.parametrize("desk", [(["Seen."], {})], indirect=True)
async def test_an_album_is_one_question(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(talk, "ALBUM_S", 0.05)
    parts = [desk.message(text, album="a", files=(SentFile(name, f"{name}.md"),))
             for name, text in (("one", "What are these?"), ("two", ""), ("three", ""))]
    await desk.says(*parts)
    await desk.app.until(lambda: any("Seen." in text for text, _ in desk.app.sent))
    assert len(desk.model.seen) == 1
    asked = str(desk.model.seen[0])
    assert "What are these?" in asked
    assert all(f"{name}.md" in asked for name in ("one", "two", "three"))


async def test_a_slow_message_holds_nobody_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reading, "PATIENCE_S", 0.05)
    handled, go_on = [], asyncio.Event()

    class Talk:
        runs = SimpleNamespace(stopping=False)

        async def handle(self, name: str, said: Incoming) -> None:
            if said.account == "slow":
                await go_on.wait()
            handled.append(said.account)

    class Store:
        async def hold(self, *_: Any) -> tuple[bool, str]:
            return True, "0"

        async def read_to(self, *_: Any) -> None: ...

    async def store() -> Store:
        return Store()

    found = [[Incoming(id="1", account="slow", chat="1")], [Incoming(id="2", account="quick", chat="2")]]

    class Polled(App):
        async def updates(self, after: str | None) -> tuple[list[Incoming], str | None]:
            return found.pop(0), "1"

    here = Talk()
    here.chat_apps = SimpleNamespace(store=store, apps={})  # type: ignore[attr-defined]
    reads = reading.Reading(here)  # type: ignore[arg-type]
    await reads.look("chat", Polled())
    await reads.look("chat", Polled())
    assert handled == ["quick"]
    go_on.set()
    assert await reads.late.settled(within=2)
    assert handled == ["quick", "slow"]


def bot(answers: Callable[[str, int], httpx.Response]) -> tuple[Telegram, list[str]]:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path.rsplit("/", 1)[1])
        return answers(asked[-1], len(asked))

    return Telegram("telegram", AppConfig(token="1:x"), httpx.MockTransport(answer)), asked  # type: ignore[arg-type]


@pytest.fixture
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    async def at_once(_: float) -> None: ...

    monkeypatch.setattr(telegram_module.asyncio, "sleep", at_once)


@pytest.mark.usefixtures("_no_waiting")
async def test_an_answer_is_sent_again_when_telegram_says_nothing() -> None:
    def answers(method: str, tried: int) -> httpx.Response:
        if tried == 1:
            raise httpx.ReadTimeout("late")
        return httpx.Response(200, json={"ok": True, "result": {}})

    app, asked = bot(answers)
    await app.send("7", "The answer.")
    assert asked == ["sendRichMessage", "sendRichMessage"]


@pytest.mark.usefixtures("_no_waiting")
async def test_telegram_that_never_answers_is_given_up() -> None:
    def answers(method: str, tried: int) -> httpx.Response:
        raise httpx.ReadTimeout("late")

    app, asked = bot(answers)
    with pytest.raises(ChatAppError):
        await app.send("7", "The answer.")
    assert len(asked) == telegram_module.TRIES


async def test_a_message_that_cant_be_read_is_left_out() -> None:
    good = {"update_id": 5, "message": {"message_id": 1, "text": "hello", "chat": {"id": 7, "type": "private"},
                                        "from": {"id": 7}}}
    found = [{"update_id": 4, "message": {"from": {"id": 7}}}, good]
    app, _ = bot(lambda method, tried: httpx.Response(200, content=json.dumps({"ok": True, "result": found})))
    read, position = await app.updates(None)
    assert [one.text for one in read] == ["hello"]
    assert position == "6"


def test_a_table_has_the_tags_telegram_knows() -> None:
    html = as_html("| Shop | Sales |\n|---|---:|\n| North | 20 |")
    assert "thead" not in html
    assert "tbody" not in html
    assert "style" not in html
    assert '<td align="right">20</td>' in html
