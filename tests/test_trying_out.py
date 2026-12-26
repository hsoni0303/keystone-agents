"""A try run shows what a standing agent would do, and does none of it."""

from typing import Any

import httpx
from langchain_core.tools import tool as plain
from langgraph.store.memory import InMemoryStore

from keystone.agents import Keystone
from keystone.core.principal import Principal
from keystone.core.specs import Worker
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.standing import Standing
from keystone.testing.serving import running

ANA = Principal(user_id="ana")
DAILY = {"kind": "schedule", "schedule": {"every": "day", "at": "08:30"}}
SENT: list[str] = []


@plain
def send_mail(to: str, text: str) -> str:
    """Send a mail."""
    SENT.append(to)
    return "sent"


@plain
def loans() -> dict[str, int]:
    """How many books are lent."""
    return {"count": 12}


def place(*script: Any, **config: Any) -> tuple[Keystone, Standing, ScriptedChatModel]:
    SENT.clear()
    model = ScriptedChatModel(script=list(script))
    tools = [with_meta(send_mail, kind="action", risk="write"), with_meta(loans, kind="view")]
    keystone = Keystone([Worker(name="clerk", description="d", report="text", tools=tools)], models={"main": model},
                        memory={"notebook": {}}, store=InMemoryStore())
    return keystone, Standing(keystone, {"try_run": True, **config}), model


def mail(to: str) -> Any:
    return call("send_mail", to=to, text="Your book is due.")


async def test_three_mails_are_listed_and_none_is_sent() -> None:
    keystone, standing, _ = place(call("loans"), mail("ann"), mail("bob"), mail("cat"), "The mails are out.")
    made = await standing.create(ANA, {"name": "Reminders", "goal": "Remind them", "trigger": DAILY, "asks": True})
    async with running(create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))) as url, \
            httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ana"}) as http:
        found = (await http.post(f"/standing/{made.id}/try")).raise_for_status().json()
        assert (await http.get("/threads")).json()["chats"] == []
    assert SENT == []
    assert [(w["tool"], w["args"]["to"], w["asks"]) for w in found["would"]] == [
        ("send_mail", name, True) for name in ("ann", "bob", "cat")]
    assert found["report"].count("send_mail") == 3
    assert (found["text"], found["error"]) == ("The mails are out.", None)
    assert (await standing.runs(ANA, made.id)) == []


async def test_one_that_may_not_ask_would_send_nothing_and_the_report_says_so() -> None:
    _, standing, _ = place(mail("ann"), "You should send one to Ann.")
    made = await standing.propose(ANA, {"name": "Reminders", "goal": "Remind them", "trigger": DAILY})
    found = await standing.try_out(ANA, made.id)
    assert (found.would, SENT) == ([], [])
    assert "nothing" in found.report


async def test_it_reads_the_notebook_and_writes_nothing_in_it() -> None:
    keystone, standing, model = place(call("note_down", text="Leave the shed out"), "Good.",
                                      call("note_down", text="They like roses"), "Well.")
    await keystone.ask("Leave the shed out from now on", user=ANA, thread_id="t")
    made = await standing.create(ANA, {"name": "Garden", "goal": "What is new?", "trigger": DAILY})
    found = await standing.try_out(ANA, made.id)
    assert [(w.tool, w.args) for w in found.would] == [("note_down", {"text": "They like roses"})]
    assert "Leave the shed out" in "\n".join(str(m.text) for m in model.seen[2])
    assert [i.title for i in await keystone.memory.items(ANA, "notebook")] == ["Leave the shed out"]


async def test_without_the_setting_there_is_no_such_route() -> None:
    keystone, standing, _ = place(try_run=False)
    made = await standing.create(ANA, {"name": "n", "goal": "g", "trigger": DAILY})
    async with running(create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))) as url, \
            httpx.AsyncClient(base_url=url, headers={"X-Keystone-User": "ana"}) as http:
        assert (await http.post(f"/standing/{made.id}/try")).status_code == 404
