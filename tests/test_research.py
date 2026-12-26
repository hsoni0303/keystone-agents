"""A research ends when code says so, asks only somebody who is there, and is honest about what it could not open."""

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import StructuredTool

from keystone.agents import Keystone, reading
from keystone.core.events import Event, subscribe
from keystone.core.research import ResearchSettings
from keystone.core.specs import Worker
from keystone.core.state import BY_AGENT, GO_AHEAD
from keystone.models.scripted import ScriptedChatModel, call
from keystone.tools.config import FetchConfig
from keystone.tools.pages import Page, PageError, PageReader
from keystone.tools.robots import allowed, rules_for
from keystone.tools.search import SearchHit, SearchQuery

OPEN, SHUT, SLOW = (f"https://{name}.example/pier" for name in ("harbour", "gazette", "archive"))
SAYS = {OPEN: "The old pier was rebuilt after the great storm.", SHUT: "The pier closes to anglers in winter."}


class Search:
    async def search(self, query: SearchQuery) -> tuple[str, list[SearchHit], list[str]]:
        return "shelf", [SearchHit(title="Pier", url=url, snippet=SAYS.get(url, "")) for url in query.text.split()], []


class Reader(PageReader):
    async def read(self, url: str, *, tables: bool = False) -> Page:
        if url == SLOW:
            await asyncio.sleep(60)
        if url == SHUT:
            raise PageError("the site lets no program in")
        return Page(url=url, title="Pier", passages=[SAYS[url]])


class Reads(ScriptedChatModel):
    """Notes every passage it is given, word for word, and finds nothing open."""

    def _next(self, messages: list[BaseMessage]) -> Any:
        text = str(messages[-1].content)
        if "The sources:" not in text:
            return call("Look", states=[{"question": "pier", "state": "answered"}])
        said = [(int(line[2]), line[6:]) for line in text.splitlines() if line.startswith("[[")]
        return call("Notes", notes=[{"question": "pier", "passage": n, "words": words, "says": words}
                                    for n, words in said])


@pytest.fixture
def told() -> Iterator[list[Event]]:
    events: list[Event] = []
    leave = subscribe(events.append)
    yield events
    leave()


def look_up(word: str) -> str:
    """Look a word up."""
    return "nothing"


def desk(*script: Any, pages: str = OPEN, **rules: Any) -> tuple[Keystone, ScriptedChatModel]:
    begins = call("research", title="The pier", questions=[{"id": "pier", "asks": "What of it?",
                                                            "searches": [pages]}])
    model = ScriptedChatModel(script=[begins, *script])
    keystone = Keystone([Worker(name="desk", description="d", report="text",
                                tools=[StructuredTool.from_function(look_up)],  # type: ignore[list-item]
                                research=ResearchSettings(model="reads", **rules))],
                        models={"main": model, "reads": Reads()}, default_model="main")
    keystone.web_search = Search()  # type: ignore[assignment]
    keystone.page_reader = Reader()
    return keystone, model


def named(told: list[Event], name: str) -> list[dict[str, Any]]:
    return [e.data for e in told if e.name == f"keystone.{name}"]


async def test_after_the_findings_there_is_one_round_with_the_tools_named() -> None:
    looks = [call("look_up", word=word) for word in ("pier", "storm")]
    keystone, model = desk(*looks, "It was rebuilt.", ask="never", then=["look_up"])
    assert "rebuilt" in (await keystone.ask("What of the pier?")).text
    answers = [str(m.content) for m in model.seen[-1] if m.type == "tool"]
    assert "nothing" in answers[1]
    assert answers[2].startswith("Not run")
    keystone, model = desk(looks[0], "It was rebuilt.", ask="never", then=[])
    await keystone.ask("What of the pier?")
    assert "Not run" in str(model.seen[-1])


async def test_a_question_has_one_research_and_then_its_answer(told: list[Event]) -> None:
    again = call("research", title="The storm", questions=[{"id": "storm", "asks": "Which one?", "searches": [OPEN]}])
    keystone, model = desk(again, "It was rebuilt.", ask="never")
    assert "rebuilt" in (await keystone.ask("What of the pier?")).text
    assert "had its research" in str(model.seen[-1])
    assert len(named(told, "research.ended")) == 1


async def test_when_its_time_is_up_a_research_goes_on_with_what_it_has(told: list[Event]) -> None:
    keystone, model = desk("It was rebuilt.", ask="never", seconds=0.4, pages=f"{OPEN} {SLOW}")
    answer = await asyncio.wait_for(keystone.ask("What of the pier?"), 20)
    assert named(told, "research.time_up") == [{"title": "The pier", "seconds": 0.4}]
    assert "the time for it was up" in str(model.seen[-1])
    assert "rebuilt" in answer.text


async def test_a_model_that_never_ends_its_notes_holds_nothing_up(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(*args: Any, **kwargs: Any) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(reading, "reply", never)
    monkeypatch.setattr(reading, "NOTED_WITHIN_S", 0.2)
    keystone, model = desk("Nothing is known.", ask="never")
    await asyncio.wait_for(keystone.ask("What of the pier?"), 20)
    assert "the model that reads them failed" in str(model.seen[-1])


async def test_a_page_nobody_can_open_counts_for_the_lines_the_search_showed(told: list[Event]) -> None:
    keystone, model = desk("It closes in winter.", ask="never", pages=f"{OPEN} {SHUT}")
    await keystone.ask("What of the pier?")
    assert [d["url"] for d in named(told, "research.read")] == [OPEN]
    assert [(d["url"], d["shown"]) for d in named(told, "research.not_read")] == [(SHUT, True)]
    found = str(model.seen[-1])
    assert "closes to anglers" in found
    assert "nobody opened the page" in found
    assert named(told, "research.round_ended")[0]["states"][0]["state"] == "answered"


@pytest.mark.parametrize(("name", "ahead", "asks"), [(None, False, True), (BY_AGENT, False, False),
                                                     (None, True, False)])
async def test_only_a_person_who_wants_to_is_shown_the_questions(name: str | None, ahead: bool, asks: bool,
                                                                 told: list[Event]) -> None:
    keystone, _ = desk("It was rebuilt.")
    ctx = keystone.context(thread_id="t")
    ctx.services |= {GO_AHEAD: True} if ahead else {}
    await keystone.begin(ctx, "desk")
    await keystone.graph(ctx, "desk").ainvoke({"messages": [HumanMessage("What of the pier?", name=name)]},
                                              config=keystone._config(ctx), context=ctx)
    assert bool(named(told, "question.asked")) is asks


ROBOTS = """User-agent: *
Disallow: /          # nobody
User-agent: my-library
User-agent: other
Disallow: /private
Allow: /private/open$
Disallow: /*?print="""


@pytest.mark.parametrize(("reader", "path", "may"), [
    ("somebody", "/a", False), ("my-library", "/a", True), ("other", "/private/x", False),
    ("my-library", "/private/open", True), ("my-library", "/private/open/x", False),
    ("my-library", "/a?print=1", False)])
def test_the_longest_rule_for_the_reader_counts(reader: str, path: str, may: bool) -> None:
    assert allowed(rules_for(ROBOTS, reader), f"https://library.example{path}") is may


async def test_a_site_that_lets_no_program_in_is_not_read_unless_it_agreed() -> None:
    asked: list[tuple[str, str]] = []

    def site(request: httpx.Request) -> httpx.Response:
        asked.append((request.url.path, request.headers["User-Agent"]))
        return httpx.Response(200, text="User-agent: *\nDisallow: /" if request.url.path == "/robots.txt" else "Open.",
                              headers={"content-type": "text/plain"})

    async def read(**settings: Any) -> Page:
        config = FetchConfig(allow_networks=["127.0.0.0/8"], user_agent="my-library/1.0", **settings)
        return await PageReader(config, httpx.MockTransport(site)).read("http://127.0.0.1/hours")

    assert (await read()).passages == ["Open."]
    with pytest.raises(PageError, match="robots"):
        await read(robots=True)
    assert asked == [("/hours", "my-library/1.0"), ("/robots.txt", "my-library/1.0")]
    assert (await read(robots=True, agreed_sites=["127.0.0.1"])).passages == ["Open."]
