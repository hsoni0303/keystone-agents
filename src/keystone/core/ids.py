"""Result ids, from one registry of kinds. A result id is a kind's prefix and a number (`p1`, `q2`); a delegated
call's results sit under the call's id (`sales1.p1`), to any depth (`research1.web1.p2`).

Registering a kind makes its ids citable everywhere at once.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from keystone.core.errors import PluginError

SEGMENT = re.compile(r"([a-z][a-z_]*?)(\d+)")


@dataclass(frozen=True)
class ResultKind:
    name: str
    prefix: str
    action: bool = False
    outside: bool = False
    """Holds content from outside (web pages, files, mail, other agents): the model only sees it fenced (G13)."""
    by_model: bool = False
    """Made by code a model wrote: its figures can be cited, but its words are no source for a number or an address."""


_KINDS: dict[str, ResultKind] = {}
_BY_PREFIX: dict[str, str] = {}


def register_kind(kind: ResultKind, *, replace: bool = False) -> ResultKind:
    """Add a result kind. Prefixes are lower-case letters and unique."""
    if not re.fullmatch(r"[a-z][a-z_]*", kind.prefix):
        raise PluginError(f"result kind '{kind.name}': prefix '{kind.prefix}' must be lower-case letters")
    owner = _BY_PREFIX.get(kind.prefix)
    if owner and owner != kind.name and not replace:
        raise PluginError(f"result kind '{kind.name}': prefix '{kind.prefix}' is already used by '{owner}'")
    if kind.name in _KINDS and not replace and _KINDS[kind.name] != kind:
        raise PluginError(f"result kind '{kind.name}' is already registered")
    _KINDS[kind.name] = kind
    _BY_PREFIX[kind.prefix] = kind.name
    return kind


for _kind in (
    ResultKind("tool", "p"),  # a tool or MCP read
    ResultKind("task", "t", by_model=True),  # a data task run by the coding agent
    ResultKind("calculation", "c"),  # a calculation (calculate)
    ResultKind("query", "q"),  # a query over a held list (query)
    ResultKind("list", "l"),  # a list made by code (make_list, labels)
    ResultKind("lookup", "j"),  # a list joined with another by key (lookup)
    ResultKind("resolve", "n"),  # names resolved to codes (resolve)
    ResultKind("period", "d"),  # a period's dates (period)
    ResultKind("passage", "s", outside=True),  # document passages found (search_docs)
    ResultKind("web", "w", outside=True),  # web results or a fetched page
    ResultKind("file", "f", outside=True),  # text or a table of an attached file (read_attachment)
    ResultKind("text", "x", outside=True),  # what a tool answered in plain text
    ResultKind("earlier", "m", outside=True),  # an answer from another chat of the person's (recall_chats)
    ResultKind("mail", "mail", outside=True),  # mails found or read in the person's mailbox
    ResultKind("event", "cal", outside=True),  # what is in the person's calendar
    ResultKind("artifact", "art", action=True),  # an artifact made (make_artifact)
    ResultKind("request", "req", action=True),  # a request drafted for the person to send (draft_request)
    ResultKind("standing", "sta", action=True),  # a standing agent proposed to the person (propose_standing_agent)
    ResultKind("draft", "dr", action=True),  # a mail or an event drafted for the person to send
):
    register_kind(_kind)


def kind(name: str) -> ResultKind:
    try:
        return _KINDS[name]
    except KeyError:
        raise PluginError(f"no result kind '{name}' (known: {', '.join(sorted(_KINDS))})") from None


def parse(segment: str) -> tuple[str, int] | None:
    """A result's own id as (kind, number): `j1` -> ("lookup", 1); None for anything else."""
    m = SEGMENT.fullmatch(segment)
    if not m or m.group(1) not in _BY_PREFIX:
        return None
    return _BY_PREFIX[m.group(1)], int(m.group(2))


def next_number(prefix: str, taken: Iterable[str]) -> int:
    """One after the highest number `taken` holds for `prefix` (a freed id is never reused while later ones live)."""
    highest = 0
    for rid in taken:
        m = SEGMENT.fullmatch(rid.rsplit(".", 1)[-1])
        if m and m.group(1) == prefix:
            highest = max(highest, int(m.group(2)))
    return highest + 1


def is_id_segment(text: str) -> bool:
    """Whether a dotted part looks like a call or result id (letters then digits)."""
    return SEGMENT.fullmatch(text) is not None
