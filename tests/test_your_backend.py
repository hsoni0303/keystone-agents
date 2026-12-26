"""A platform that brings an MCP server and prompts, and nothing else: its tools, its figures, its writes."""

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from keystone.agents import Keystone
from keystone.artifacts.material import Material
from keystone.artifacts.sketches import SketchKind, SketchSpec
from keystone.context.after_question import the_day
from keystone.core.holding import hold
from keystone.core.principal import Principal
from keystone.core.project import Project, ProjectConfig
from keystone.core.run import RunContext
from keystone.core.specs import Worker
from keystone.models.scripted import ScriptedChatModel, call
from keystone.own_agents import OwnAgentsConfig, own_agent_problems
from keystone.tools.screen import on_screen, screen_of
from keystone.verify import Answer, Claim, TableRef, render_object
from keystone.verify.comparing import unstated

BACKEND = '''
from mcp.server.fastmcp import FastMCP
backend = FastMCP("desk", log_level="ERROR")

@backend.tool(meta={"keystone": {"kind": "rows", "whole": True, "units": {"rows.price": "money:EUR"}}})
def flights() -> dict:
    """Flights."""
    return {"rows": [{"offer": "F1", "price": 168}, {"offer": "F2", "price": 142}]}

@backend.tool(meta={"keystone": {"risk": "write"}})
def book(offer: str) -> dict:
    """Book one."""
    return {"offer": offer, "status": "booked"}

backend.run()
'''


def desk(folder: Path, *script: Any, tools: list[str] | None = None) -> Keystone:
    (folder / "backend.py").write_text(BACKEND)
    return Keystone(
        [Worker(name="planner", description="d", prompt="You plan trips.", report="text",
                mcp={"server": "backend", "tools": tools})],
        models={"main": ScriptedChatModel(script=list(script))}, default_model="main",
        mcp={"backend": {"command": sys.executable, "args": [str(folder / "backend.py")], "trusted": True}})


async def test_figures_have_their_unit_and_a_write_waits_for_a_yes(tmp_path: Path) -> None:
    keystone = desk(tmp_path, call("flights"), "F2 costs {p1.rows[1].price}.", call("book", offer="F2"),
                    "Done.")
    assert "€142" in (await keystone.ask("What does F2 cost?")).text
    waits = await keystone.ask("Book it", thread_id="t")
    assert waits.interrupts, "a tool that changes something waits, whatever the model does"
    await keystone.close()


@pytest.mark.parametrize(("named", "problems"), [(["flights", "book"], 1), (None, 0)])
def test_ready_bots_may_have_its_tools_before_it_was_asked(tmp_path: Path, named: list[str] | None, problems: int
                                                           ) -> None:
    keystone = desk(tmp_path, tools=named)
    config = OwnAgentsConfig.model_validate({"entry": "planner", "ready": [
        {"name": "Watch", "does": "d", "tools": ["flights"]}, {"name": "Other", "does": "d", "tools": ["trains"]}]})
    keystone.project = Project(tmp_path, ProjectConfig(), {}, {"own_agents": config}, None)
    assert len(own_agent_problems(keystone)) == problems


def test_an_agent_is_told_the_day_and_the_time_where_the_person_is() -> None:
    ctx = RunContext(principal=Principal(user_id="ana", timezone="Asia/Kolkata"), services={"today": date(2026, 3, 2)})
    assert the_day(ctx, "q", {}) == ("Today is Monday, 02 March 2026. When this was asked it was 12:00 for the person, "
                                     "in the time zone Asia/Kolkata (UTC+05:30).")


def test_a_table_says_whether_it_is_the_answer_or_backs_it_up() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"name": "Ash", "open": True}]})
    tables = [TableRef(ref="{p1.rows}", title="Trees", in_chat=True), TableRef(ref="{p1.rows}")]
    said = render_object(Answer(summary="Ash.", tables=tables), ctx.results)
    assert "**Trees**\n\n| name" in said.text
    assert "*Details*\n\n| name" in said.text
    assert [t["in_chat"] for t in said.data["tables"]] == [True, False]
    assert said.data["tables"][0]["rows"] == [{"name": "Ash", "open": "yes"}]


def test_a_short_list_and_a_table_of_ones_own_stand_among_the_words() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"name": "Ash", "cost": 5}]})
    hold(ctx, {"rows": [{"name": str(n)} for n in range(9)]})
    said = render_object(Answer(summary="Ash wins.\n\nIt is the cheaper one.", compared=[
        ["", "Ash", "Birch"], ["Cost", "{p1.rows[0].cost}", "a | b"], ["Shade"]]), ctx.results)
    assert said.text.startswith("Ash wins.\n\n|  | Ash | Birch |\n|---|---|---|\n"
                         "| Cost | 5 | a \\| b |\n| Shade |  |  |\n\n"
                         "It is the cheaper one.")
    shown = render_object(Answer(summary="Ash.", tables=[TableRef(ref="{p2.rows}")]),
                          ctx.results).data["tables"]
    assert shown[0]["in_chat"], "a list that is the only one stands there too"


DOT = '<svg viewBox="0 0 680 200"><circle cx="9" cy="9" r="4" fill="url(#g)"/><text x="9" y="9">{p1.n}</text></svg>'


@pytest.mark.parametrize(("svg", "fine"), [
    (DOT, True), (DOT.replace(' viewBox="0 0 680 200"', ""), False), (DOT.replace("circle", "image"), False),
    (DOT.replace("<text", '<text onclick="x()"'), False), (DOT.replace("#g", "https://a.example"), False),
    ('<!DOCTYPE svg [<!ENTITY a "a">]>' + DOT, False), (DOT.replace("</text>", ""), False),
    (DOT.replace("circle", "script"), False)])
def test_a_sketch_holds_shapes_and_words_only(svg: str, fine: bool) -> None:
    ctx = RunContext()
    hold(ctx, {"n": 7})
    material, spec = Material(ctx.results, ctx.display), SketchSpec(title="A dot", svg=svg)
    assert (not list(spec.problems(material))) is fine
    if fine:
        assert b">7</text>" in SketchKind().make(spec, material).files[0].data


@pytest.mark.parametrize(("text", "claims", "asked"), [
    ("Ash costs {p1.rows[0].cost}, which is over the budget of {p1.rows[1].cost}.", 0, 1),
    ("Ash at {p1.rows[0].cost} fits, while Birch at {p1.rows[1].cost} is over it.", 1, 1),
    ("Ash at {p1.rows[0].cost} fits, while Birch at {p1.rows[1].cost} is over it.", 2, 0),
    ("Over four nights Ash costs {p1.rows[0].cost}.", 0, 0)])
def test_what_keeps_to_a_budget_is_a_comparison_and_each_is_stated(text: str, claims: int, asked: int) -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"name": "Ash", "cost": 5}, {"name": "Birch", "cost": 8}]})
    one = Claim(relation="less", figures=["{p1.rows[0].cost}", "{p1.rows[1].cost}"])
    assert len(list(unstated([("summary", text)], [one] * claims, ctx.results))) == asked


def test_the_app_says_what_is_open_and_the_agent_opens_another_place() -> None:
    screen = screen_of({"screen": {"at": "Bots", "shows": "Fare watch", "places": ["Jobs", "Notes"]}})
    assert "Bots: Fare watch" in str(on_screen(RunContext(services=screen), "q", {}))
    assert screen_of({"screen": {"places": "Jobs"}}) == screen_of({}) == {}
