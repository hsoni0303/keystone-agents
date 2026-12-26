"""What went wrong is heard: drafts a check sent back, and what a person writes against an answer."""

import httpx

from keystone.agents import Keystone
from keystone.core.principal import Principal, thread_key
from keystone.core.specs import Worker
from keystone.evals.comparing import accept
from keystone.evals.results import CaseAbout, Results, Run
from keystone.models.scripted import ScriptedChatModel
from keystone.observability import Observability, ObservabilityConfig
from keystone.observability.answers import Feedback
from keystone.server import create_app
from keystone.server.config import ServerConfig
from keystone.testing.serving import running

ANA = Principal(user_id="ana")
CHAT = thread_key(ANA, "t")


def library(*script: str, **feedback: object) -> tuple[Keystone, Observability, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    keystone = Keystone([Worker(name="desk", description="d", report="text")], models={"main": model})
    return keystone, Observability(keystone, ObservabilityConfig.model_validate({"feedback": {
        "readers": ["editor"], **feedback}})), model


async def test_an_answer_that_a_check_sent_back_is_listed_with_the_check() -> None:
    keystone, _, _ = library("There are 77 roses.", "There are many roses.", "Fine.")
    await keystone.ask("How many roses?", user=ANA, thread_id=CHAT)
    await keystone.ask("Thanks", user=ANA, thread_id=CHAT)
    who = {"X-Keystone-User": "eve", "X-Keystone-Roles": "editor"}
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    async with running(app) as url, httpx.AsyncClient(base_url=url, headers=who) as http:
        assert (await http.get("/review")).json()["answers"] == []
        [found] = (await http.get("/review?sent_back=true")).json()["answers"]
        assert (found["question"], found["sent_back"]) == ("How many roses?", ["figures"])
        assert "sent back: figures" in found["wrong"]


async def test_what_the_person_noted_goes_along_with_their_next_question_only() -> None:
    keystone, seen, model = library("Fine.", "Good.", "Well.", tell_agents=True)
    first = await keystone.ask("Which roses?", user=ANA, thread_id=CHAT)
    assert seen.answers is not None
    await seen.answers.rate(ANA, "t", first.run_id, Feedback(rating="down", note="only the red ones"))
    for _ in range(2):
        await keystone.ask("And now?", user=ANA, thread_id=CHAT)
    told = ["only the red ones" in "\n".join(str(m.text) for m in asked[-2:]) for asked in model.seen]
    assert told == [False, True, False]


async def test_without_the_setting_nobody_is_told() -> None:
    keystone, seen, model = library("Fine.", "Good.")
    first = await keystone.ask("Which roses?", user=ANA, thread_id=CHAT)
    assert seen.answers is not None
    await seen.answers.rate(ANA, "t", first.run_id, Feedback(rating="down", note="only the red ones"))
    await keystone.ask("And now?", user=ANA, thread_id=CHAT)
    assert "only the red ones" not in str(model.seen[-1])


def test_a_decision_has_its_numbers() -> None:
    def results(passed: int) -> Results:
        cases = [CaseAbout(id=f"c{n}", family=f"c{n}", fingerprint="f", split="train" if n < 6 else "held_out")
                 for n in range(8)]
        return Results(suite="s", cases=cases, runs=[
            Run(case=c.id, number=1, outcome="passed" if n < passed or n >= 6 else "failed")
            for n, c in enumerate(cases)])

    found = accept(results(3), results(6)).measured
    assert (found["train"].cases, found["train"].before, found["train"].after) == (6, 0.5, 1.0)
    assert found["held_out"].before == found["held_out"].after == 1.0
