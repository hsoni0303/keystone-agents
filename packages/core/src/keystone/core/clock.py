"""The day a run takes as today: one day for the whole run, in the pack's timezone."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from keystone.core.pack import calendar_of
from keystone.core.principal import Principal
from keystone.core.run import RunContext


def zone(ctx: RunContext) -> ZoneInfo:
    return ZoneInfo(calendar_of(ctx.pack).timezone)


def zone_of(person: Principal, other: ZoneInfo | None = None) -> ZoneInfo:
    """The person's own timezone, where their sign-in gives one."""
    other = other or ZoneInfo("UTC")
    try:
        return ZoneInfo(person.timezone) if person.timezone else other
    except (ZoneInfoNotFoundError, ValueError):
        return other


def own_zone(ctx: RunContext) -> ZoneInfo:
    return zone_of(ctx.principal, zone(ctx))


def today(ctx: RunContext) -> date:
    """The run's day. The first one asked for holds until the run ends, so a run over midnight has one today."""
    given = ctx.service("today")
    if isinstance(given, date):
        return given.date() if isinstance(given, datetime) else given
    day = datetime.now(zone(ctx)).date()
    ctx.services["today"] = day
    return day
