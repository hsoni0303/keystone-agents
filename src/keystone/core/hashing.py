"""Codes: those that follow from what they stand for, so that every process comes to the same one, and new ones."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any


def new_id() -> str:
    """An id for something new that is kept: long enough to be the only one, short enough for an address."""
    return uuid.uuid4().hex[:12]


def fingerprint(value: Any, digits: int = 16) -> str:
    """The same for the same value, whatever order its keys are in."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:digits]


def secret_hash(secret: str) -> str:
    """How a key, a ticket or a code is kept: enough to know it again, and nothing that could be used."""
    return hashlib.sha256(secret.encode()).hexdigest()


def share_of(*words: str) -> float:
    """A place from 0 to 1 that these words always have, spread evenly: whoever takes a quarter of all takes those
    below 0.25."""
    return int(hashlib.sha256(":".join(words).encode()).hexdigest()[:12], 16) / 16**12
