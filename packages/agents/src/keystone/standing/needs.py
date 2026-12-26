"""What a standing agent's work needs, looked at by code before a run: whether the page answers, the account is signed
in, the folder exists. It is cheaper than an agent that finds it out, and says plainly what is missing."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING

from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.core.standing import StandingError

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.standing")

Check = Callable[[Principal, str], Awaitable[str | None]]
"""Looks for one thing, as `drive/plans` in `folder: drive/plans`: what is missing, in words, or None."""
NEEDS = "needs"
"""The service with checks that other parts bring."""
MOST = 5


def own_checks(keystone: Keystone) -> dict[str, Check]:
    async def page(_: Principal, url: str) -> str | None:
        try:
            await keystone.page_reader.answers(url)
        except KeystoneError as exc:
            return exc.message
        return None

    return {"page": page, **keystone.services.get(NEEDS, {})}


def _parts(need: str) -> tuple[str, str]:
    name, _, what = need.partition(":")
    return name.strip(), what.strip()


def checked_needs(needs: Sequence[str], checks: Mapping[str, Check]) -> list[str]:
    """What a person says it needs, each `<check>: <what>`; refused where no check of that name is there."""
    if len(needs) > MOST:
        raise StandingError(f"it can need at most {MOST} things")
    for need in needs:
        name, what = _parts(need)
        if name not in checks or not what:
            raise StandingError(f"nothing here can look for '{need}'",
                                fix=f"write it as one of: {', '.join(f'{c}: …' for c in checks)}")
    return [f"{name}: {what}" for name, what in map(_parts, needs)]


async def missing(needs: Sequence[str], checks: Mapping[str, Check], person: Principal) -> list[str]:
    """What is not there now. A check that breaks says nothing against the work: the run finds out."""
    found = []
    for need in needs:
        name, what = _parts(need)
        if name not in checks:
            continue
        try:
            if (why := await checks[name](person, what)) is not None:
                found.append(why)
        except Exception:
            log.exception("the check '%s' of a standing agent failed", name)
    return found
