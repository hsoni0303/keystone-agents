"""What time it is for a run. Its day is one for the whole run, in the pack's timezone."""

from __future__ import annotations

from datetime import date, datetime, time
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


def now(ctx: RunContext) -> datetime:
    """The time on the person's own clock. In a run whose day was given, it is noon of that day."""
    given = ctx.services.get("today")
    at = datetime.now(own_zone(ctx))
    if isinstance(given, datetime):
        return given.astimezone(own_zone(ctx)) if given.tzinfo else given.replace(tzinfo=own_zone(ctx))
    if isinstance(given, date) and given != at.astimezone(zone(ctx)).date():
        return datetime.combine(given, time(12), own_zone(ctx))
    return at


def today(ctx: RunContext) -> date:
    """The run's day. The first one asked for holds until the run ends, so a run over midnight has one today."""
    given = ctx.service("today")
    if isinstance(given, date):
        return given.date() if isinstance(given, datetime) else given
    day = datetime.now(zone(ctx)).date()
    ctx.services["today"] = day
    return day
