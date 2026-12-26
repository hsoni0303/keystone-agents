"""Jobs that are set up in a chat, started by hand or paused, and what a chat tells of itself."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import httpx
import pytest
from ag_ui.core import RunAgentInput, UserMessage
from langchain_core.tools import StructuredTool

from keystone.agents import Keystone
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.principal import Principal
from keystone.core.specs import Worker
from keystone.models.scripted import ScriptedChatModel, call
from keystone.notes import Notes
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.server.titles import first_title
from keystone.standing import Cause, Look, Seen, Standing, Trigger
from keystone.testing.serving import running

ANA = Principal(user_id="ana")
START = datetime(2026, 6, 1, 8, tzinfo=UTC)
DAILY = {"kind": "schedule", "schedule": {"every": "day", "at": "09:00"}}


class Gate(Trigger):
    """The gate counts for itself, and says when a line is crossed."""

    kind = "gate"
    catches_up = True
    above: float = 0
    counted: ClassVar[int] = 0

    @classmethod
    def for_line(cls, figure: Any, *, above: float | None, **_: Any) -> Trigger | None:
        return cls(above=above) if above is not None and "visitors" in figure.what else None

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return "when the gate says so"

    async def check(self, look: Look) -> Seen:
        before = look.seen.get("counted", self.counted)
        fired = Cause(kind=self.kind, words=f"{self.counted - before} came.") if self.counted > before else None
        return Seen(next_at=look.now + timedelta(hours=1), seen={"counted": self.counted}, fired=fired)


def visitors() -> dict[str, int]:
    """Visitors so far today."""
    return {"visitors": 12}


def loans() -> dict[str, int]:
    """Books lent today."""
    return {"loans": 12}


def asks_for_a_line(field: str, **more: Any) -> Any:
    def step(messages: list[Any]) -> Any:
        ref = re.findall(rf"\w+\.{field}", " ".join(str(m.content) for m in messages))
        return call("propose_standing_agent", name="Line", goal="How many are there?", when="line",
                    watch=f"{{{ref[0] if ref else field}}}", above=20, **more)
    return step


def desks(*script: Any, **standing: Any) -> tuple[Keystone, Standing]:
    tools: list[Any] = [StructuredTool.from_function(visitors), StructuredTool.from_function(loans),
                        "propose_standing_agent"]
    keystone = Keystone([Worker(name=name, description="d", report="text", tools=tools) for name in ("desk", "night")],
                        models={"main": ScriptedChatModel(script=list(script))}, entry=["desk", "night"])
    Notes(keystone, {})
    config = {"triggers": {"gate": f"{__name__}:Gate"}, **standing}
    return keystone, Standing(keystone, config, now=lambda: START)


@pytest.mark.parametrize(("from_chat", "asked_for", "state"), [
    ("ask", None, ["proposed"]), ("allow", True, ["on"]), ("allow", False, ["proposed"]), ("never", None, [])])
async def test_what_a_person_asked_for_runs_at_once_where_the_project_allows_it(
        from_chat: str, asked_for: bool | None, state: list[str]) -> None:
    keystone, standing = desks(call("propose_standing_agent", name="Visitors", goal="How many came?", when="schedule",
                                    every="week", on=["monday"], **({} if asked_for is None else {
                                        "asked_for": asked_for})), "As you say.",
                               from_chat=from_chat)
    await keystone.ask("Tell me every Monday how many came", user=ANA, agent="desk")
    assert [a.state for a in await standing.page(ANA)] == state


async def test_a_reminder_that_is_moved_does_not_stand_twice() -> None:
    def reminds(**more: Any) -> Any:
        return call("propose_standing_agent", name="Water", goal="Say it is time to drink", when="once",
                    date="tomorrow", asked_for=True, **more)
    keystone, standing = desks(reminds(at=["08:00"]), "I will.", reminds(at=["09:00"], instead_of="tea"),
                               reminds(at=["09:00"], instead_of="water"), "It is moved.", from_chat="allow")
    await keystone.ask("Remind me to drink tomorrow at 8", user=ANA, agent="desk")
    await keystone.ask("Make that 9", user=ANA, agent="desk")
    [left] = await standing.page(ANA)
    assert "09:00" in left.trigger["at"]


@pytest.mark.parametrize(("tool", "kind"), [("visitors", "gate"), ("loans", "band")])
async def test_a_line_asked_for_in_a_chat_may_be_a_trigger_of_your_own(tool: str, kind: str) -> None:
    keystone, standing = desks(call(tool), asks_for_a_line(tool), "It waits for your yes.")
    await keystone.ask("Tell me when it goes above 20", user=ANA, agent="desk")
    made = (await standing.page(ANA))[0]
    assert (made.kind, made.trigger["above"]) == (kind, 20)


async def test_an_agent_that_may_not_work_alone_proposes_a_job_for_one_that_may() -> None:
    keystone, standing = desks(call("loans"), asks_for_a_line("loans"), asks_for_a_line("loans", agent="night"),
                               "It waits for your yes.", agents=["night"])
    await keystone.ask("Tell me when it goes above 20", user=ANA, agent="desk")
    assert [made.entry for made in await standing.page(ANA)] == ["night"]


async def test_after_a_pause_of_all_a_trigger_may_tell_what_happened_meanwhile() -> None:
    _, standing = desks()
    made = await standing.create(ANA, {"name": "gate", "goal": "g", "trigger": {"kind": "gate"}})
    await standing.pause_all(ANA)
    Gate.counted += 3
    await standing.resume_all(ANA)
    seen = await standing.look(await standing.get(ANA, made.id), standing.rules.person)
    assert seen.fired is not None
    assert seen.fired.words == "3 came."


async def test_a_job_run_by_hand_knows_what_it_waits_for_otherwise() -> None:
    _, standing = desks()
    made = await standing.create(ANA, {"name": "daily", "goal": "g", "trigger": DAILY})
    assert "09:00" in (await standing.run_now(ANA, made.id)).cause.hint


def test_a_title_leaves_out_what_the_app_says_of_the_screen() -> None:
    assert first_title("[Screen: the spring show]\nWhich roses?", DEFAULT_DISPLAY) == "Which roses?"
    assert first_title("[sic] is what they wrote", DEFAULT_DISPLAY) == "[sic] is what they wrote"
    assert first_title("[Which roses?]", DEFAULT_DISPLAY) == "[Which roses?]"


async def test_a_chat_keeps_who_answered_last_what_was_sent_meanwhile_and_its_notes() -> None:
    keystone, _ = desks()
    sent: list[bool] = []

    def steered(messages: list[Any]) -> Any:
        sent.append(keystone.steer(next(iter(keystone._live)), "only the harbour") is not None)
        return call("loans")

    keystone.models.get(None).script = [  # type: ignore[attr-defined]
        "It is open.", steered, "All at the harbour."]
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    async with running(app) as url, httpx.AsyncClient(base_url=url, timeout=10) as http:
        for agent, question in (("desk", "Is it open?"), ("night", "How many loans?")):
            asked = RunAgentInput(thread_id="t", run_id=agent, state={}, tools=[], context=[], forwarded_props={},
                                  messages=[UserMessage(id=f"q-{agent}", role="user", content=question)])
            await http.post(f"/agents/{agent}", json=asked.model_dump(mode="json", by_alias=True),
                            headers={"accept": "text/event-stream"})
        chat = (await http.get("/threads/t/messages")).json()
        assert sent == [True]
        assert chat["agent"] == "night"
        assert [(s["question"], s["text"]) for s in chat["sent_meanwhile"]] == [("q-night", "only the harbour")]
        for body in ({"title": "Roses", "thread_id": "t"}, {"title": "Tulips"}):
            await http.post("/notes", json=body)
        [note] = (await http.get("/notes?thread_id=t")).json()["notes"]
        assert (note["title"], note["colour"]) == ("Roses", None)
        teal = (await http.patch(f"/notes/{note['id']}", json={"colour": "teal"})).json()
        assert (teal["colour"], teal["updated_at"]) == ("teal", note["updated_at"]), "its place stays"
        assert (await http.patch(f"/notes/{note['id']}", json={"colour": "beige"})).status_code == 422
