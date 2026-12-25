"""The `standing:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict


class StandingConfig(Strict):

    agents: list[str] | None = Field(default=None, description=(
        "the agents that may work by themselves (default: the entry agents). An agent with a graph of its own or one "
        "elsewhere in its team can't be kept from acting, so it must be named here"))
    max_per_person: int = Field(default=20, gt=0, description="standing agents a person may have")
    max_running: int = Field(default=4, gt=0, description="runs at once, over all servers")
    min_minutes: int = Field(default=15, gt=0, description="the shortest time between two looks")
    moved_by: float = Field(default=0.0, ge=0, lt=1, description=(
        "the share a figure must have moved by to be told, `0.05` for 5% (default: any move)"))
    tries: int = Field(default=3, gt=0, description="how often a run that fails is tried")
    tell_failures_after: int = Field(default=3, gt=0, description=(
        "looks and scheduled runs in a row that go wrong before their person is told"))
    run_minutes: float = Field(default=30.0, gt=0, description="the longest one run may take")
    keep_days: int = Field(default=90, gt=0, description="how long runs, news and what is done are kept")
    look_seconds: float = Field(default=10.0, gt=0, description="how often the clock is looked at")
    triggers: dict[str, str] = Field(default_factory=dict, description=(
        "triggers of your own: a name and the import path of a `keystone.standing.Trigger`"))
    notify: ImplSpec | None = Field(default=None, description=(
        "`{impl: pkg.mod:make}`: `make()` gives what is called with each piece of news and its standing agent: send "
        "mail or push from there. The news is listed either way"))
