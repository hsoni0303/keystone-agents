"""What an agent keeps of its own work: written by itself, read in every chat and job, and by no other agent."""

from datetime import timedelta
from typing import Any

import pytest
from langgraph.store.memory import InMemoryStore

from keystone.agents import Keystone
from keystone.agents.unattended import Unattended
from keystone.core.principal import Principal
from keystone.core.results import utcnow
from keystone.core.specs import Worker
from keystone.memory import Memory
from keystone.models.scripted import ScriptedChatModel, call

ANA = Principal(user_id="ana")
RULE = "We leave out the days before a holiday"


def desk(*script: Any, **memory: Any) -> tuple[Keystone, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    agents = [Worker(name=n, description="d", report="text") for n in ("desk", "clerk")]
    config = {"notebook": {}, "profile": {"learn": False}, **memory}
    return Keystone(agents, models={"main": model}, default_model="main", entry=["desk", "clerk"], memory=config,
                    store=InMemoryStore()), model


def told(model: ScriptedChatModel) -> str:
    return "\n".join(str(m.text) for m in model.seen[-1])


async def notes(keystone: Keystone) -> list[str]:
    return [i.title for i in await keystone.memory.items(ANA, "notebook")]


async def test_a_line_counts_in_another_chat_and_in_a_job_and_for_no_other_agent() -> None:
    keystone, model = desk(call("note_down", text=RULE), "Fine.", "Well.", "Good.", "Quiet.")
    await keystone.ask("Leave those out", agent="desk", user=ANA, thread_id="a")
    await keystone.ask("How is it?", agent="desk", user=ANA, thread_id="b")
    assert RULE in told(model)
    ctx = Unattended(since=utcnow()).apply(keystone.context(ANA, thread_id="job"))
    await keystone.ask("How is it?", agent="desk", context=ctx)
    assert RULE in told(model)
    await keystone.ask("How is it?", agent="clerk", user=ANA, thread_id="c")
    assert RULE not in told(model)
    assert RULE not in str(model.seen[-1][0].text)


async def test_a_line_is_changed_struck_out_and_brought_back() -> None:
    keystone, _ = desk(call("note_down", text=RULE), "a", call("note_down", line=1, text="We leave out Mondays"), "b",
                       call("note_down", line=1), "c", call("note_down", line=4, text="No such line"), "d")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    changed = (await keystone.memory.items(ANA, "notebook"))[0]
    assert (changed.title, changed.before, changed.agent) == ("We leave out Mondays", RULE, "desk")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    assert await notes(keystone) == []
    await keystone.memory.take_back(ANA, "notebook", changed.id)
    assert await notes(keystone) == ["We leave out Mondays"]
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    assert await notes(keystone) == ["We leave out Mondays"]


@pytest.mark.parametrize(("text", "why"), [
    ("Rent is $4,200", "figure"), ("x" * 300, "240"), ("They hold shares of the shop", "never")])
async def test_what_code_refuses(text: str, why: str) -> None:
    keystone, model = desk(call("note_down", text=text), "Fine.", never={"holdings": r"\bhold\b.*\bshares\b"})
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    assert await notes(keystone) == []
    assert why in told(model)


async def test_nothing_is_noted_where_nothing_is_kept() -> None:
    keystone, _ = desk(call("note_down", text=RULE), "a", call("note_down", text=RULE), "b")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a", incognito=True)
    await keystone.memory.choose(ANA, learn=False)
    await keystone.ask("q", agent="desk", user=ANA, thread_id="b")
    assert await notes(keystone) == []


async def test_it_is_full_and_a_line_goes_by_itself() -> None:
    today = utcnow().date()
    keystone, model = desk(call("note_down", text="Until the festival", until=(today + timedelta(days=1)).isoformat()),
                           "a", call("note_down", text="One more"), "b", "c", notebook={"most": 1})
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    assert await notes(keystone) == ["Until the festival"]
    ctx = keystone.context(ANA, thread_id="b")
    ctx.services["today"] = today + timedelta(days=2)
    await keystone.ask("q", agent="desk", context=ctx)
    assert "Until the festival" not in told(model)


async def test_a_line_the_person_put_right_is_theirs() -> None:
    keystone, model = desk(call("note_down", text=RULE), "a", call("note_down", line=1, text="Never mind"), "b")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    id = (await keystone.memory.items(ANA, "notebook"))[0].id
    await keystone.memory.change(ANA, "notebook", id, title="We leave out Fridays")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="a")
    assert await notes(keystone) == ["We leave out Fridays"]
    assert "only they change it" in told(model)


async def test_a_binder_has_its_own() -> None:
    keystone, model = desk(call("note_down", text=RULE), "a", "b", "c")

    async def place(ctx: Any) -> str:
        return "festival" if str(ctx.thread_id).startswith("in") else ""

    keystone.memory.place_of = place
    await keystone.ask("q", agent="desk", user=ANA, thread_id="out")
    await keystone.ask("q", agent="desk", user=ANA, thread_id="in")
    assert RULE not in told(model)
    await keystone.ask("q", agent="desk", user=ANA, thread_id="out2")
    assert RULE in told(model)


def test_without_the_section_nobody_has_one() -> None:
    keystone = Keystone([Worker(name="desk", description="d")], models={"main": ScriptedChatModel()}, memory={})
    assert "notebook" not in keystone.memory.kinds
    assert "note_down" not in {t.name for t in keystone.builder.tools_for(keystone.agent())}


async def test_what_took_a_place_can_be_undone() -> None:
    keystone, _ = desk()
    memory: Memory = keystone.memory
    kind: Any = memory.kind("profile")
    shelf = memory.shelf(ANA, "profile")
    old = await kind.save(shelf, "Wants short answers")
    new = await kind.save(shelf, "Wants long answers", instead=old.id)
    assert new.before == "Wants short answers"
    back = await memory.take_back(ANA, "profile", new.id)
    assert back is not None
    assert (back.title, back.id) == ("Wants short answers", old.id)
    assert [i.title for i in await memory.items(ANA, "profile")] == ["Wants short answers"]
    assert await memory.take_back(ANA, "profile", old.id) is None
    assert await memory.items(ANA, "profile") == []
