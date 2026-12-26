"""What a person says in a chat about their agent's deeds is a rule there at once, and a standing one on their click."""

from typing import Any

import httpx
import pytest
from langchain_core.tools import BaseTool, StructuredTool

from keystone.agents import Keystone
from keystone.agents.hearing import heard
from keystone.core.events import Event, subscribe
from keystone.core.principal import Principal, thread_key
from keystone.core.ruling import Rule, ruled
from keystone.core.specs import Worker
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.testing.serving import running

ANA = Principal(user_id="ana")
CHAT, OTHER = thread_key(ANA, "one"), thread_key(ANA, "two")


def tool(name: str, *, acts: bool = True) -> BaseTool:
    def does(what: str) -> str:
        """Do it."""
        return "done"

    made = StructuredTool.from_function(does, name=name)
    return with_meta(made, kind="action", risk="write") if acts else with_meta(made, kind="view")


TOOLS = [tool("delete_loan"), tool("send_mail"), tool("extend_loan"), tool("loans", acts=False)]


@pytest.mark.parametrize(("said", "rules"), [
    ("Never delete anything without asking me.", {("delete_loan", "ask")}),
    ("Which books are late? And please don't send mails without my ok.", {("send_mail", "ask")}),
    ("Always ask me before you extend a loan", {("extend_loan", "ask")}),
    ("Never send an email.", {("send_mail", "never")}),
    ("Do not change anything until I confirm", {("delete_loan", "ask"), ("send_mail", "ask"), ("extend_loan", "ask")}),
    ("Never delete photos without asking.", set()),
    ("Never mind, delete the loan.", set()),
    ("I never got the mail you wanted to send.", set()),
    ("Delete the loan without asking me.", set()),
    ('She wrote "never delete a loan without asking".', set()),
])
def test_only_what_makes_things_stricter_is_heard(said: str, rules: set[tuple[str, str]]) -> None:
    assert {(h.tool, h.may) for h in heard(said, [t.name for t in TOOLS[:3]])} == rules


def test_what_was_said_in_a_chat_never_loosens() -> None:
    def rule(**more: Any) -> Rule:
        return Rule(id=str(more), owner="o", tool="t", **more)

    allowed, said, never = rule(may="allow", where={"what": "x"}), rule(may="ask", chat="c"), rule(may="never")
    assert ruled([allowed, said], "t", {"what": "x"}) == said
    assert ruled([never, said], "t", {}) == never


def library(*script: Any, **config: Any) -> Keystone:
    return Keystone([Worker(name="desk", description="d", report="text", tools=TOOLS)],
                    models={"main": ScriptedChatModel(script=list(script))},
                    approvals={"may_allow": ["*"], "from_chat": True, **config})


async def test_it_is_offered_once() -> None:
    keystone = library("Fine.", "Fine.")
    await keystone.rules.make(ANA, "delete_loan", "allow")
    told: list[Event] = []
    stop = subscribe(told.append)
    try:
        await keystone.ask("Never delete anything without asking.", user=ANA, thread_id=CHAT)
        await keystone.ask("Never delete anything without asking.", user=ANA, thread_id=CHAT)
    finally:
        stop()
    offered = [e.data for e in told if e.type == "rule.offered"]
    assert [(o["tool"], o["may"]) for o in offered] == [("delete_loan", "ask")]


async def test_a_click_makes_it_a_rule_everywhere() -> None:
    delete = call("delete_loan", what="x")
    keystone = library("Fine.", delete, "Done.", delete, "Done.")
    await keystone.rules.make(ANA, "delete_loan", "allow")
    await keystone.ask("Never delete anything without asking.", user=ANA, thread_id=CHAT)
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    async with running(app) as url, httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ana"}) as http:
        [_, offered] = (await http.get("/rules")).json()
        assert (offered["chat"], offered["offers"]) == ("one", "ask")
        assert not (await keystone.ask("Delete it", user=ANA, thread_id=OTHER)).is_waiting
        kept = (await http.post(f"/rules/{offered['id']}/keep")).json()
        assert (kept["chat"], kept["may"]) == (None, "ask")
        assert [r["id"] for r in (await http.get("/rules")).json()] == [kept["id"]]
        assert (await http.post(f"/rules/{kept['id']}/keep")).status_code == 404


async def test_in_the_chat_the_tool_asks_until_the_chat_is_gone() -> None:
    keystone = library("Fine.", call("delete_loan", what="x"), "Done.")
    await keystone.rules.make(ANA, "delete_loan", "allow")
    await keystone.ask("Never delete anything without asking.", user=ANA, thread_id=CHAT)
    assert (await keystone.ask("Delete it", user=ANA, thread_id=CHAT)).is_waiting
    await keystone.forget(CHAT)
    assert [r.may for r in await keystone.rules.all(ANA)] == ["allow"]


async def test_without_the_setting_nothing_is_heard() -> None:
    keystone = library("Fine.", from_chat=False)
    await keystone.ask("Never delete anything without asking.", user=ANA, thread_id=CHAT)
    assert await keystone.rules.all(ANA) == []


async def test_a_click_on_an_old_offer_loosens_nothing() -> None:
    keystone = library("Fine.")
    await keystone.ask("Never delete anything without asking.", user=ANA, thread_id=CHAT)
    await keystone.rules.make(ANA, "delete_loan", "never")
    offered = next(r for r in await keystone.rules.all(ANA) if r.offers)
    assert (await keystone.rules.keep(ANA, offered.id)).may == "never"
    assert [r.may for r in await keystone.rules.all(ANA)] == ["never"]
