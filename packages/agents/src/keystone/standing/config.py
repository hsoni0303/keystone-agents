"""The `standing:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.plugins import ImplSpec
from keystone.core.ruling import May
from keystone.core.standing.schedule import Schedule
from keystone.core.strict import Strict


class LooksAround(Strict):
    when: Schedule = Field(default_factory=lambda: Schedule(every="workday"), description=(
        "how often, as `{every: workday, at: \"08:00\"}`; in the person's own time zone where it is known"))
    goal: str = Field(default="", description="what it looks for (default: the one thing they may have missed)")


class StandingConfig(Strict):

    agents: list[str] | None = Field(default=None, description=(
        "the agents that may work by themselves (default: the entry agents). An agent with a graph of its own or one "
        "elsewhere in its team can't be kept from acting, so it must be named here"))
    from_chat: May = Field(default="ask", description=(
        "what a person asks for in a chat (`propose_standing_agent`): `ask`: it waits for their yes; `allow`: it runs "
        "at once, and only what the agent thought of itself waits; `never`: agents set nothing up"))
    looks_around: LooksAround | None = Field(default=None, description=(
        "the agent with `role: assistant` looks by itself for what its person should know: at their first visit, and "
        "then at these times. It tells only what is worth it, and changes nothing (default: it waits to be asked)"))
    max_per_person: int = Field(default=20, gt=0, description="standing agents a person may have")
    max_running: int = Field(default=4, gt=0, description="runs at once, over all servers")
    min_minutes: int = Field(default=15, gt=0, description="the shortest time between two looks")
    moved_by: float = Field(default=0.0, ge=0, lt=1, description=(
        "the share a figure must have moved by to be told, `0.05` for 5% (default: any move)"))
    tries: int = Field(default=3, gt=0, description="how often a run that fails is tried")
    tell_failures_after: int = Field(default=3, gt=0, description=(
        "looks and scheduled runs in a row that go wrong before their person is told"))
    run_minutes: float = Field(default=30.0, gt=0, description="the longest one run may take")
    answer_hours: float = Field(default=72.0, gt=0, description=(
        "how long a run that asked its person waits for the answer (only those that may ask: `asks: true`)"))
    pause_unread: int | None = Field(default=None, gt=0, description=(
        "pause a standing agent when its person has looked at none of the last so many pieces of news it told them "
        "(default: never)"))
    unread_days: float = Field(default=5, ge=0, description=(
        "with `pause_unread`: only when they have looked at nothing it told for at least so many days, so that a "
        "busy weekend stops nothing"))
    keep_days: int = Field(default=90, gt=0, description="how long runs, news and what is done are kept")
    look_seconds: float = Field(default=10.0, gt=0, description="how often the clock is looked at")
    triggers: dict[str, str] = Field(default_factory=dict, description=(
        "triggers of your own: a name and the import path of a `keystone.standing.Trigger`"))
    feeds: dict[str, ImplSpec] = Field(default_factory=dict, description=(
        "what people can follow all the time, by name: `{impl: pkg.mod:make}`, where `make()` gives a "
        "`keystone.standing.Feed`. With one there is the trigger `updates`"))
    most_a_day: int = Field(default=8, gt=0, description=(
        "runs that `updates` starts for one standing agent in a day; what comes after that is told together later, and "
        "only what is pressing at once"))
    webhooks: bool = Field(default=False, description=(
        "the trigger `webhook`: other systems wake a standing agent with a signed `POST /hooks/{id}`"))
    needs: dict[str, ImplSpec] = Field(default_factory=dict, description=(
        "checks of your own for what a standing agent `needs` before it works, by name: `make()` gives "
        "`async (person, what) -> str | None`, what is missing in words. `page` and `account` are there"))
    fewer: bool = Field(default=False, description=(
        "`POST /standing/news/{id}/fewer`: a person says under a piece of news that they want fewer like it; its agent "
        "leaves such things out, and stays silent when nothing else is new"))
    try_run: bool = Field(default=False, description=(
        "people can try a standing agent out: `POST /standing/{id}/try` lets it work once, notes what it would change "
        "or send instead of doing it, and says so"))
    notify: ImplSpec | None = Field(default=None, description=(
        "`{impl: pkg.mod:make}`: `make()` gives what is called with each piece of news and its standing agent: send "
        "mail or push from there. The news is listed either way"))
