"""A person is told when work that their agent gave to others has ended. The standing agent that does it is set up by
code with the first piece of work, once for each person, and they can pause it like any other."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.core.standing import Cause
from keystone.core.words import phrase
from keystone.standing.triggers import Look, Seen, Trigger
from keystone.tools import WORK_STATUS

if TYPE_CHECKING:
    from keystone.standing.book import Standing

KIND = "thread_done"
NAME, WHEN = phrase("Work that has ended"), phrase("when work given to other agents has ended")
GOAL = phrase("Work you gave to other agents for me has ended. Tell me what came of it.")
HOW = ("Call {tool} once with names={names}, and look nothing else up. Then tell the person in one sentence what came "
       "of it, and in at most two short lines more what matters most. Say of each piece that failed, was stopped or "
       "waits for their answer that it did.")
ENDED = phrase("“{title}” has ended.")
WAITS = phrase("“{title}” waits for your answer in its chat.")
FAILED, STOPPED = phrase("“{title}” could not be finished."), phrase("“{title}” was stopped.")
SAID = {"waiting": WAITS, "failed": FAILED, "cancelled": STOPPED}
LOOKS_AGAIN = timedelta(minutes=10)
"""While work goes on: the end of a run wakes the trigger, unless that server was gone by then."""


class WorkEnded(Trigger):
    """Work in chats that agents opened has come to an end, whichever: finished, failed, stopped, or waiting for the
    person. What one question asked for is told together, once the last of it has ended."""

    kind = KIND
    catches_up: ClassVar[bool] = True
    waits: ClassVar[bool] = True

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return display.say(WHEN)

    async def check(self, look: Look) -> Seen:
        assert look.person is not None
        pieces: dict[str, list[Any]] = defaultdict(list)
        for work in await look.services["channels"].work(await look.person()):
            if not work.incognito:
                pieces[work.placed.run_id].append(work)
        told: dict[str, str] = dict(look.seen.get("told") or {})
        ended = [w for together in pieces.values() if not any(w.going for w in together)
                 for w in together if w.end is not None and told.get(w.id) != w.end]
        there = {w.id: w.going for together in pieces.values() for w in together}
        kept = {id: end for id, end in (told | {w.id: w.end for w in ended}).items() if id in there}
        seen = Seen(next_at=look.now + LOOKS_AGAIN if any(there.values()) else None, seen={"told": kept})
        news = [w for w in ended if w.by_agent]
        if look.first or not news:
            return seen
        names = json.dumps([w.title for w in news], ensure_ascii=False)
        return seen.model_copy(update={"fired": Cause(
            kind=self.kind, words=" ".join(look.display.say(SAID.get(w.state, ENDED), title=w.title) for w in news),
            hint=HOW.format(tool=WORK_STATUS, names=names), facts={"threads": [w.id for w in news]})})


async def set_up(standing: Standing, person: Principal, entry: str) -> bool:
    """One for each person, whichever server is asked first: its id follows from who they are."""
    store, keystone = await standing.store(), standing.keystone
    id_ = uuid.uuid5(uuid.NAMESPACE_OID, f"{KIND} {person.hashed_id()}").hex
    if (found := await store.get(id_)) is None:
        if not keystone.features.standing or WORK_STATUS not in keystone.agents[entry].tool_names():
            return False
        say = keystone.display.say
        try:
            made = await standing.create(person, {"name": say(NAME), "goal": say(GOAL), "entry": entry,
                                                  "trigger": {"kind": KIND}, "tell": "always", "keep": True}, id=id_)
        except KeystoneError:
            return False
        found = await store.get(id_) or made
    await standing.wake(person, KIND)
    return found.state == "on" or (found.paused is not None and found.paused.why == "signed_out")
