"""What a person sets for the browser of their agents, from their settings to the run."""

from typing import Any

import pytest

from keystone.agents import Keystone
from keystone.computer.config import OWN_CHOICES
from keystone.core.principal import Principal
from keystone.core.run import RunContext
from keystone.core.specs import Worker
from keystone.preferences import PreferenceError, Preferences

ANA = Principal(user_id="ana")


def made(**computer: Any) -> tuple[Keystone, Preferences]:
    ks = Keystone([Worker(name="desk", description="d", report="text")], models={}, computer=computer)
    return ks, Preferences(ks, {})


async def test_they_choose_and_the_run_knows() -> None:
    ks, preferences = made(own_choices=True, captchas="agent")
    assert (await preferences.of(ANA))["captchas"] == "agent", "until they choose, the project's counts"
    await preferences.change(ANA, {
        "captchas": "person", "trusted_sites": ["https://Wiki.example/start", "wiki.example"],
        "closed_sites": ["bank.example"]})
    ctx = RunContext(principal=ANA)
    for note in ks.on_run:
        await note(ctx)
    own = ctx.service(OWN_CHOICES)
    assert (own.captchas, own.trusted, own.closed) == ("person", ["wiki.example"], ["bank.example"])


async def test_without_the_project_s_leave_there_is_nothing_to_choose() -> None:
    _, preferences = made(captchas="agent")
    with pytest.raises(PreferenceError):
        await preferences.change(ANA, {"captchas": "person"})


@pytest.mark.parametrize("wrong", ["everything", "two words.example", ""])
async def test_only_sites_are_taken(wrong: str) -> None:
    _, preferences = made(own_choices=True)
    with pytest.raises(PreferenceError):
        await preferences.change(ANA, {"trusted_sites": [wrong]})
