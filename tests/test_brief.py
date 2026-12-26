"""The brief: switched on by saying so, with sections that know what the person set, and not on closed days."""

from datetime import UTC, date, datetime, time
from typing import Any

import pytest

from keystone.agents import Keystone
from keystone.brief import Briefs
from keystone.core.errors import KeystoneError
from keystone.core.pack import Calendar
from keystone.core.principal import Principal
from keystone.core.specs import Worker
from keystone.core.standing import Schedule
from keystone.models.scripted import ScriptedChatModel, call
from keystone.notices import Notices
from keystone.preferences import Preferences
from keystone.standing import Standing

ANA = Principal(user_id="ana")
FRIDAY = datetime(2026, 12, 25, 12, tzinfo=UTC)
WORKDAYS = Schedule(every="workday", at=(time(8),))


def every_closed() -> Any:
    return lambda day: True


def own_days() -> Any:
    return lambda day: day.day == 28


def garden() -> Any:
    async def plants(person: Principal, look: Any) -> str:
        return f"News of {look.preferences['plant']}."

    return plants


def place(*script: Any) -> tuple[Keystone, Briefs, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    keystone = Keystone([Worker(name="desk", description="d", report="text",
                                tools=["morning_brief", "propose_standing_agent"])], models={"main": model})
    Preferences(keystone, {"fields": {"plant": {"type": "text", "about": "what they grow", "default": "roses"}}})
    Notices(keystone, {})
    Standing(keystone, {})
    return keystone, Briefs(keystone, {"sections": ["due", "garden"], "own": {
        "garden": {"title": "Garden", "code": {"impl": f"{__name__}:garden"}}}}), model


async def test_it_is_switched_on_moved_and_off_with_one_question_each() -> None:
    keystone, briefs, _ = place(call("morning_brief", on=True, at="8:45"), "It comes.",
                                call("morning_brief", on=True, at="08:45"), "It comes already.",
                                call("morning_brief", on=False), "It is off.")
    asked = await keystone.ask("Send me a brief every morning at 8:45", user=ANA, thread_id="t")
    [question] = asked.interrupts.values()
    assert "08:45" in question["question"]
    assert "Garden" in question["question"]
    await keystone.resume("Yes", thread_id="t", user=ANA)
    kept, _ = await briefs.of(ANA)
    assert kept is not None
    assert kept.at == time(8, 45)
    assert not (await keystone.ask("Send me a brief at 8:45", user=ANA, thread_id="t")).is_waiting
    assert (await keystone.ask("Stop the brief", user=ANA, thread_id="t")).is_waiting
    await keystone.resume("Yes", thread_id="t", user=ANA)
    assert await briefs.of(ANA) == (None, None)


async def test_a_no_changes_nothing() -> None:
    keystone, briefs, _ = place(call("morning_brief", on=True), "It stays off.")
    await keystone.ask("Send me a brief", user=ANA, thread_id="t")
    await keystone.resume("No", thread_id="t", user=ANA)
    assert await briefs.of(ANA) == (None, None)


async def test_a_section_by_code_knows_what_the_person_set() -> None:
    _, briefs, _ = place()
    assert [p.text for p in (await briefs.write(ANA)).parts] == ["News of roses."]


def test_workdays_pass_over_closed_days_and_other_days_do_not() -> None:
    listed = Calendar.model_validate({"closed": ["2026-12-28"]})
    coded = Calendar.model_validate({"closed": {"impl": f"{__name__}:own_days"}})
    for calendar in (listed, coded):
        assert calendar.next(WORKDAYS, FRIDAY).date() == date(2026, 12, 29)
        assert calendar.next(Schedule(every="day", at=(time(8),)), FRIDAY).date() == date(2026, 12, 26)
    assert Calendar().next(WORKDAYS, FRIDAY).date() == date(2026, 12, 28)


def test_a_calendar_that_is_always_closed_says_so() -> None:
    with pytest.raises(KeystoneError, match="is closed"):
        Calendar.model_validate({"closed": {"impl": f"{__name__}:every_closed"}}).next(WORKDAYS, FRIDAY)
