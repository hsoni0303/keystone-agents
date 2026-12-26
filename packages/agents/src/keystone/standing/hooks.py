"""A standing agent that something outside wakes: a system of the project's calls `POST /hooks/{id}`, signed as Standard
Webhooks says (standardwebhooks.com). What it sends is text from outside: the agent reads it fenced, and it can start
no more than the run that its person set up."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.standing import Cause
from keystone.core.words import phrase
from keystone.standing.triggers import Look, Seen, Trigger

if TYPE_CHECKING:
    from keystone.standing.book import Standing

PREFIX = "whsec_"
WITHIN = timedelta(minutes=5)
"""How far a message's time may be from now, so that one that was overheard can't be sent again later."""
MOST_WAITING = 20
KNOWN = 200
"""Ids of messages that are remembered, so that one sent twice counts once."""
LONGEST = 64_000
CALLED = phrase("when its webhook is called")
ONE_CAME, SOME_CAME = phrase("Its webhook was called."), phrase("Its webhook was called {n} times.")
HOW = "What was sent is held for you as {ref}."


def new_secret() -> str:
    return PREFIX + base64.b64encode(secrets.token_bytes(24)).decode()


def signature(secret: str, id: str, at: str, body: bytes) -> str:
    """What a sender signs a message with: `v1,` and the HMAC-SHA256 of its id, its time and its body."""
    key = base64.b64decode(secret.removeprefix(PREFIX))
    signed = hmac.new(key, f"{id}.{at}.".encode() + body, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(signed).decode()}"


def is_signed(secret: str, headers: Mapping[str, str], body: bytes, now: datetime) -> bool:
    """Whether the message is from who has the secret, and was sent just now."""
    id, at = headers.get("webhook-id", ""), headers.get("webhook-timestamp", "")
    try:
        sent = datetime.fromtimestamp(int(at), UTC)
        right = signature(secret, id, at, body)
    except (ValueError, OverflowError, OSError, binascii.Error):
        return False
    given = headers.get("webhook-signature", "").split(" ")
    return bool(id) and abs(now - sent) <= WITHIN and any(
        hmac.compare_digest(one.encode(), right.encode()) for one in given)


def _read(body: str) -> dict[str, Any]:
    """What was sent, with its fields where it is JSON, so that they can be cited."""
    try:
        said = json.loads(body)
    except (ValueError, RecursionError):
        return {"text": body}
    return said if isinstance(said, dict) else {"text": body}


class WebhookTrigger(Trigger):
    """Something calls its address. Calls that come while it works, or sooner after its last run than
    `standing.min_minutes`, are told together."""

    kind = "webhook"
    waits: ClassVar[bool] = True

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        return display.say(CALLED)

    async def check(self, look: Look) -> Seen:
        standing: Standing = look.services["standing"]
        waiting, ran = list(look.seen.get("waiting") or []), look.seen.get("ran")
        if look.first or not waiting:
            return Seen(next_at=None, seen={} if look.first else look.seen)
        soonest = datetime.fromisoformat(ran) + timedelta(minutes=standing.config.min_minutes) if ran else look.now
        if soonest > look.now:
            return Seen(next_at=soonest, seen=look.seen)
        said = ONE_CAME if len(waiting) == 1 else SOME_CAME
        return Seen(next_at=None, seen={**look.seen, "waiting": [], "ran": look.now.isoformat()}, fired=Cause(
            kind=self.kind, words=look.display.say(said, n=len(waiting)), facts={"new": len(waiting)}, hint=HOW,
            brought=[_read(body) for body in waiting], outside=True))


def with_call(watch: Mapping[str, Any], id: str, body: str) -> dict[str, Any] | None:
    """What the trigger keeps, with this call waiting; the same when it has it already, None when there is no room."""
    known, waiting = list(watch.get("ids") or []), list(watch.get("waiting") or [])
    if id in known:
        return dict(watch)
    if len(waiting) >= MOST_WAITING:
        return None
    return {**watch, "ids": [*known, id][-KNOWN:], "waiting": [*waiting, body]}
