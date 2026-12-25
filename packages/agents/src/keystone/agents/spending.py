"""What questions use (`ks.spending`): counted for the run, its chat and its person's day, and held against the limits
on them. `limits.cost` and `limits.tokens` of the agent a person asks hold for one question, `spending.per_day` for all
of a person's questions on one day, on every server together."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from keystone.core.check import models_named, team
from keystone.core.clock import today
from keystone.core.display import Display, money, number
from keystone.core.errors import LimitExceededError, Location, Problem
from keystone.core.run import RunContext
from keystone.core.settings import as_settings
from keystone.core.specs import AgentSpec
from keystone.core.strict import Strict
from keystone.core.words import phrase
from keystone.models import METER, Meter, Price, PriceOf, Prices, Spent, Used
from keystone.storage import Day, SpendingHere, SpendingStore

log = logging.getLogger("keystone.agents")

PURSE = "purse"
"""The service with the run's `Purse`."""
ALLOWED = "limits_of_question"
"""The service with the limits of the agent the person asked."""

TOKENS = phrase("{} tokens")

Per = Literal["question", "day"]
What = Literal["cost", "tokens"]
WHAT: tuple[What, ...] = ("cost", "tokens")


class Allowance(Strict):

    cost: float | None = Field(default=None, gt=0, description="in the project's currency (each model needs its price)")
    tokens: int | None = Field(default=None, gt=0, description="those read and those written together")


class SpendingConfig(Strict):

    per_day: Allowance | None = Field(default=None, description=(
        "what one person's questions may use on one day, on all servers together"))
    at_day_limit: Literal["stop", "ask"] = Field(default="stop", description=(
        "`stop`: the running question answers with what it has, and new ones are refused until the next day; `ask`: "
        "the person is asked whether to go on, for as much again, and may say yes as often as they like"))
    prices: dict[str, Price] = Field(default_factory=dict, description=(
        "prices of models that have none under `models:` (given in Python, for instance), by their name there or by "
        "the provider's own"))
    currency: str | None = Field(default=None, description="what prices are in, `EUR` (default: the pack's currency)")
    keep_days: int = Field(default=90, ge=1, description="how long people's days are kept")


class More(BaseModel):
    """By how much the person let a question go over its limit."""

    cost: float = 0.0
    tokens: int = 0


class Purse(BaseModel):
    """What one run has used. Its whole team shares it, and it goes with the run to another server."""

    spent: Spent = Field(default_factory=Spent)
    more: More = Field(default_factory=More)
    settled: Used = Field(default_factory=Used)
    """What of it is counted in the person's day."""
    day: Day | None = None
    chat: Used | None = None
    cut_short: bool = False
    """Some member stopped early at the limit."""

    @property
    def unsettled(self) -> Used:
        return self.spent.total - self.settled

    @classmethod
    def kept(cls, notes: Mapping[str, Any] | None) -> Purse:
        """As it was when it was noted. What wasn't counted in the day by then was so before the run ended there."""
        purse = cls.model_validate(notes or {})
        purse.settled = purse.spent.total
        return purse


@dataclass(frozen=True)
class Reached:
    """A limit that is used up."""

    per: Per
    what: What
    used: float
    limit: float


class SpentUpError(LimitExceededError):
    code = "spending.used_up"


class Spending:
    def __init__(self, config: SpendingConfig | Mapping[str, Any] | None, models: Any, display: Display,
                 ready: Callable[[], Awaitable[None]], *, on: bool = True) -> None:
        """`config`: the project's `spending:`; without one, days and chats are not counted. `on`: the feature."""
        self.on = on
        self.keeps = on and config is not None
        self.config = as_settings(SpendingConfig, config)
        self.price_of: PriceOf = Prices(models, self.config.prices)
        self.store: SpendingStore = SpendingHere()
        self.display = display
        self._ready = ready

    def __bool__(self) -> bool:
        return self.keeps

    # one run

    async def note(self, ctx: RunContext) -> None:
        """A run begins or goes on: from here on its model calls are counted."""
        if self.on:
            METER.set(Meter(ctx.services.setdefault(PURSE, Purse()).spent, self.price_of))

    async def ended(self, ctx: RunContext, _: Any = None) -> None:
        """A run stopped working, however it did. Its person never waits on a problem here."""
        METER.set(None)
        try:
            await self.settle(ctx)
        except Exception:
            log.exception("what a question used could not be counted")

    async def settle(self, ctx: RunContext) -> None:
        """Count what is new in the person's day and in the chat, and see what others added to them."""
        purse: Purse | None = ctx.service(PURSE)
        if purse is None or not self.keeps:
            return
        new, whose, day = purse.unsettled, ctx.principal.hashed_id(), today(ctx)
        if not new.tokens:
            purse.day = purse.day or await self.store.of_day(whose, day)
            return
        purse.settled = purse.settled + new
        try:
            purse.day, purse.chat = await self.store.add(whose, day, ctx.thread_id or ctx.run_id, new)
        except BaseException:
            purse.settled = purse.settled - new
            raise
        if purse.day.tokens == new.tokens:  # their first of the day
            await self.store.tidy(day - timedelta(days=self.config.keep_days))

    def reached(self, ctx: RunContext) -> list[Reached]:
        """The limits this run has used up."""
        purse: Purse | None = ctx.service(PURSE)
        if purse is None:
            return []
        limits: list[tuple[Per, Used, Any, More]] = [("question", purse.spent.total, ctx.service(ALLOWED), purse.more)]
        if purse.day is not None and self.keeps:
            more = More(cost=purse.day.more_cost, tokens=purse.day.more_tokens)
            limits.append(("day", purse.day + purse.unsettled, self.config.per_day, more))
        found = []
        for per, used, allowed, over in limits:
            for what in WHAT:
                most = getattr(allowed, what, None)
                if most is not None and getattr(used, what) >= (limit := most + getattr(over, what)):
                    found.append(Reached(per, what, getattr(used, what), limit))
        return found

    async def go_on(self, ctx: RunContext, reached: Iterable[Reached]) -> None:
        """The person lets it go on: as much again from here, on each limit it reached."""
        purse: Purse = ctx.service(PURSE)
        for one in reached:
            allowed = ctx.service(ALLOWED) if one.per == "question" else self.config.per_day
            more = one.used - one.limit + getattr(allowed, one.what)
            if one.per == "question":
                setattr(purse.more, one.what, getattr(purse.more, one.what) + more)
            else:
                await self.store.allow(ctx.principal.hashed_id(), today(ctx), **{one.what: more})
                purse.day = await self.store.of_day(ctx.principal.hashed_id(), today(ctx))

    # as people and apps read it

    @property
    def currency(self) -> str:
        return self.config.currency or self.display.currency.code

    def reads(self, what: str, amount: float) -> str:
        """`$0.52`, `120,400 tokens`."""
        return money(amount, self.config.currency, self.display, None) if what == "cost" else \
            self.display.say(TOKENS, number(int(amount), 0, self.display))

    def facts(self, ctx: RunContext) -> dict[str, Any]:
        """What the run used so far, for the person's app. No cost where no model has a price."""
        purse: Purse | None = ctx.service(PURSE)
        if purse is None:
            return {}
        spent = purse.spent
        return {**self.told(spent.total, priced=spent.priced), "unpriced": list(spent.unpriced),
                "guessed": spent.guessed, "models": {
                    name: self.told(used, priced=name not in spent.unpriced) for name, used in spent.models.items()},
                "chat": self.told(purse.chat, priced=spent.priced or bool(purse.chat.cost)) if purse.chat else None}

    def told(self, used: Used, *, priced: bool = True) -> dict[str, Any]:
        cost = {"cost": round(used.cost, 6), "currency": self.currency, "reads": self.reads("cost", used.cost)}
        return {"tokens": used.tokens, "read": used.read, "cached": used.cached, "stored": used.stored,
                "written": used.written, **(cost if priced else dict.fromkeys(cost))}

    async def of_person(self, ctx: RunContext, days: int = 30) -> dict[str, Any]:
        """The day of `ctx`'s person, what is left of it, and their days before."""
        await self._ready()
        now, whose = today(ctx), ctx.principal.hashed_id()
        day, per_day = await self.store.of_day(whose, now), self.config.per_day
        limits = {what: most + getattr(day, f"more_{what}") for what in WHAT
                  if (most := getattr(per_day, what, None)) is not None}
        before = await self.store.days(whose, now - timedelta(days=days - 1))
        return {"today": self._day(day), "limit": limits or None,
                "left": {w: max(0, most - getattr(day, w)) for w, most in limits.items()} or None,
                "days": [self._day(d) for d in before]}

    def _day(self, day: Day) -> dict[str, Any]:
        return {"day": day.day.isoformat(), **self.told(day, priced=bool(day.cost))}

    async def of_chat(self, thread: str) -> dict[str, Any]:
        await self._ready()
        used = await self.store.of_chat(thread)
        return self.told(used, priced=bool(used.cost))

    async def forget_chat(self, thread: str) -> None:
        if self.keeps:
            await self._ready()
            await self.store.leave_chat(thread)


def spending_problems(agents: Mapping[str, AgentSpec], spending: Spending, default: str | None,
                      others: Iterable[str]) -> list[Problem]:
    """A limit on the cost with a model in reach that has no price: what it costs would count for nothing. `others`:
    models that any agent's tools may use."""
    if not isinstance(spending.price_of, Prices) or not spending.on:
        return []
    everywhere = spending.config.per_day is not None and spending.config.per_day.cost is not None
    limited = {name: f"agents.{name}.limits.cost" for name, spec in agents.items() if spec.limits.cost is not None}
    if everywhere:
        limited["*"] = "spending.per_day.cost"
    found = []
    for name, where in limited.items():
        used = {m for spec in (agents.values() if name == "*" else team(name, dict(agents))) for m in (
            *models_named(spec).values(), *([default] if spec.model is None else []))}
        missing = spending.price_of.missing({*others, *filter(None, used)})
        if missing:
            found.append(Problem(code="spending.no_price", message=f"{where}: no price for {', '.join(missing)}",
                                 fix="give each its `price:` under `models:`", location=Location(path=where)))
    return found + [Problem(
        code="spending.no_cache_price", severity="warning", location=Location(path=f"models.{name}.price"),
        message=f"models.{name}: what its cache holds is counted at the price of reading, which is not what it costs",
        fix="add `cached:` and `stored:` to its `price:` (what the provider asks for reading from and writing to its "
            "cache)") for name in spending.price_of.without_cache()]
