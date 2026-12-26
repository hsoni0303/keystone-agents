"""The person's assistant looks by itself for what they should know: at their first visit, and then at set times. It
stands among their jobs, where they change, pause or delete it."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.core.standing import zone
from keystone.core.words import phrase

if TYPE_CHECKING:
    from keystone.standing.book import Standing

NAME = phrase("Looks around for you")
GOAL = phrase(
    "Look through what of mine you can read, such as what is under way, mail, calendar and to-dos. Tell me the one "
    "thing I would most want to know and may have missed: a date that comes close, two things that clash, something "
    "that waits for me or was left open. At most 40 words in all and at most two figures: what it is, and what you "
    "could do about it. No caveats, nothing else you saw, and not a word on what you could not read. Do nothing yet. "
    "When nothing is worth my time, there is nothing to tell.")


async def look_around(standing: Standing, person: Principal, entry: str, timezone: str | None = None) -> None:
    """Set it up for them and have it look at once. Its id follows from who they are, so there is one."""
    wanted, say = standing.config.looks_around, standing.keystone.display.say
    if wanted is None or not standing.keystone.features.standing:
        return
    id_ = uuid.uuid5(uuid.NAMESPACE_OID, f"looks_around {person.hashed_id()}").hex
    try:
        when = wanted.when.model_dump(mode="json")
        if there := person.timezone or timezone:
            when["timezone"] = zone(there).key
        if await (await standing.store()).get(id_) is None:
            await standing.create(person, {"name": say(NAME), "goal": wanted.goal or say(GOAL), "entry": entry,
                                           "trigger": {"kind": "schedule", "schedule": when}}, id=id_)
            await standing.run_now(person, id_)
    except KeystoneError:  # nobody can be had again here while they are away
        return
