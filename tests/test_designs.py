"""Designs: sheets a model writes, drawn by a browser that says what can't be read on them."""

import base64
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from keystone.agents import Keystone
from keystone.artifacts.designs import DesignSpec, page_of
from keystone.artifacts.material import Material
from keystone.computer.pages import Drawn, Seen
from keystone.core.results import InMemoryResultStore, Results
from keystone.core.specs import Worker
from keystone.models.scripted import ScriptedChatModel, call

POSTER = {"title": "Summer party", "size": "a4", "sheets": ["<h1>Summer party</h1><p>In the garden</p>"],
          "styles": "h1 {font-size: 90px}"}


class Browser:
    def __init__(self, *wrong: str) -> None:
        self.wrong, self.pages = list(wrong), list[str]()

    async def open(self, pages: Sequence[str]) -> list[Seen]:
        return []

    async def draw(self, page: str, width: int, height: int, *, only_look: bool = False) -> Drawn:
        self.pages.append(page)
        said = {"wrong": [self.wrong.pop(0)]} if self.wrong and only_look else {}
        return Drawn.model_validate(said | {} if only_look else {"pictures": [base64.b64encode(b"picture")],
                                                                "pdf": base64.b64encode(b"paper")})


async def test_what_runs_out_of_a_sheet_goes_back_and_the_files_are_drawn(tmp_path: Path) -> None:
    told: list[str] = []

    def better(messages: list[Any]) -> Any:
        told.append(str(messages[-1].content))
        return call("submit_report", **POSTER | {"styles": "h1 {font-size: 60px}"})

    keystone = Keystone(
        [Worker(name="clerk", description="d", report="text", tools=["make_artifact"])], root=tmp_path,
        artifacts={"kinds": {"design": {}}},
        models={"main": ScriptedChatModel(script=[
            call("make_artifact", kind="design", brief="A poster for the summer party in the garden"),
            call("submit_report", **POSTER), better, "Here it is."])})
    browser = keystone.artifacts.browser = Browser("“Summer party” runs 80 px out of its sheet")
    reply = await keystone.ask("A poster for our summer party", agent="clerk", thread_id="one")
    assert "runs 80 px out of its sheet" in told[0]
    [made] = reply.artifacts
    assert [f["name"] for f in made["files"]] == ["summer-party.png", "summer-party.pdf", "summer-party.html"]
    assert keystone.file("one", made["id"], "summer-party.png").read_bytes() == b"picture"
    assert "font-size: 60px" in browser.pages[-1]


def test_a_sheet_loads_nothing_and_runs_nothing() -> None:
    material = Material(Results(InMemoryResultStore()))
    page = page_of(DesignSpec.model_validate(POSTER), material)
    assert "default-src 'none'" in page
    assert "script-src" not in page
    wrong = DesignSpec.model_validate(POSTER | {
        "sheets": ["<script>x()</script><img src='https://a.example/x.png' onload='x()'>{q1.total}"],
        "styles": "a {background: url(https://a.example/x.png)}"})
    said = " ".join(why for _, why in wrong.problems(material))
    for part in ("<script> can't be used", "leads out of the page", "does not run here", "can load nothing", "q1"):
        assert part in said


def test_a_sheet_that_brings_its_own_section_is_drawn_once() -> None:
    material = Material(Results(InMemoryResultStore()))
    own = '\n<section class="sheet warm"><h1>Summer party</h1></section>'
    page = page_of(DesignSpec.model_validate(POSTER | {"sheets": [own, "<h1>Back</h1>"]}), material)
    assert page.count("<section") == 2
