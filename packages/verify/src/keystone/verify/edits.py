"""Corrections as edits (G15): a refused draft is changed place by place, not written again. A place is written as
the refusal shows it: `findings[2]`, `figures[0].ref`, `summary`. Every place is read in the draft as it stands, so
one change never moves another, and changes are made together or not at all."""

from __future__ import annotations

import copy
import re
from collections import Counter
from collections.abc import Collection, Mapping
from typing import Any

from keystone.core.views import shortened, text_of

Place = tuple[str | int, ...]
_PLACE = re.compile(r"[A-Za-z_]\w*(?:\[\d+\]|\.[A-Za-z_]\w*)*")
_STEP = re.compile(r"\[(\d+)\]|([A-Za-z_]\w*)")
SHOWN_CHARS = 600
PART = {"replace", "with"}


def place_of(path: str) -> Place | None:
    """A path as its keys and indexes; None when it names no place."""
    path = path.strip()
    return tuple(int(i) if i else name for i, name in _STEP.findall(path)) if _PLACE.fullmatch(path) else None


def _written(place: Place) -> str:
    return "".join(f"[{step}]" if isinstance(step, int) else f".{step}" for step in place).lstrip(".")


def holder_of(draft: Any, place: Place) -> Any:
    """The list or object a place is in; None when the draft has no such thing."""
    node = draft
    for step in place[:-1]:
        inside = (isinstance(node, list) and isinstance(step, int) and step < len(node)) or \
            (isinstance(node, dict) and isinstance(step, str) and step in node)
        if not inside:
            return None
        node = node[step]
    return node


def _there(draft: Any, place: Place) -> Any:
    """What the draft has at a place; None when there is nothing."""
    holder = holder_of(draft, place)
    try:
        return None if holder is None else holder[place[-1]]
    except (KeyError, IndexError, TypeError):
        return None


def _no_place(draft: dict[str, Any], path: str, place: Place, new: int, fields: Collection[str]) -> str | None:
    """Why nothing can be put at a place, or None. `new`: how many items the changes add to the list it is in."""
    if place[0] not in fields and place[0] not in draft:
        return f"`{place[0]}` is no field (the fields: {', '.join(fields)})"
    holder, last = holder_of(draft, place), place[-1]
    if isinstance(holder, list) and isinstance(last, int):
        if last < len(holder) + new:
            return None
        return f"`{path}` is no place in your draft: the list has {len(holder)} items, the next is [{len(holder)}]"
    return None if isinstance(holder, dict) and isinstance(last, str) else f"`{path}` is no place in your draft"


def _rewritten(text: Any, value: Any) -> tuple[Any, list[str]]:
    """The new value of a place, and what is wrong with it. For a long text, such as a script, it may be what changes
    in it: `{"replace": …, "with": …}`, or a list of these."""
    parts = value if isinstance(value, list) else [value]
    if not isinstance(text, str) or not parts or not all(isinstance(p, dict) and p.keys() == PART for p in parts):
        return value, []
    wrong = []
    for old, new in ((str(p["replace"]), str(p["with"])) for p in parts):
        if (times := text.count(old) if old else 0) == 1:
            text = text.replace(old, new)
        else:
            wrong.append(f"“{old[:80]}” stands in it {times} times: `replace` must name a part that is there once")
    return text, wrong


def shorter(draft: dict[str, Any], changes: Mapping[str, Any]) -> list[str]:
    """What to ask of changes that put a list in place of a longer one. A writer that corrects one entry often sends
    only that one, and the others, which nobody objected to, would be gone without a word."""
    asked = []
    for path, value in changes.items():
        was = _there(draft, place) if (place := place_of(path)) else None
        if isinstance(value, list) and value and isinstance(was, list) and len(value) < len(was):
            asked.append(f"`{path}` has {len(was)} entries and you sent {len(value)}: the others would be gone. Where "
                         f"only one changes, send its place, `{path}[0]`; to take one out, send null for its place. "
                         "Send the same again if the list is to be shorter")
    return asked


def changed(draft: dict[str, Any], changes: Mapping[str, Any], fields: Collection[str]
            ) -> tuple[dict[str, Any], list[str]]:
    """The draft with each change made: a place and its new value (or `_rewritten`). A list's next place adds
    an item, and None removes what is at a place or in a list. With anything wrong, all of it is said and nothing is
    changed."""
    problems: list[str] = []
    sets: list[tuple[Place, Any]] = []
    drops: list[Place] = []
    new = Counter(p[:-1] for path, value in changes.items() if value is not None and (p := place_of(path))
                  and isinstance(held := holder_of(draft, p), list) and isinstance(p[-1], int) and p[-1] >= len(held))
    for path, value in changes.items():
        place = place_of(path)
        if place is None:
            problems.append(f"`{path}` names no place: write it as in the refusal, `points[1]` or `figures[0].ref`")
        elif why := _no_place(draft, path, place, new[place[:-1]], fields):
            problems.append(why)
        elif value is None:
            drops.append(place)
        else:
            put, wrong = _rewritten(_there(draft, place), value)
            problems += [f"`{path}`: {why}" for why in wrong]
            sets.append((place, [v for v in put if v is not None] if isinstance(put, list) else put))
    if problems:
        return draft, problems
    anew = {place for place, _ in sets}
    under = [place for place, _ in sets if any(place[:n] in anew for n in range(1, len(place)))]
    if under:
        return draft, [f"`{_written(place)}` is in a part you also send anew: send one of the two" for place in under]
    drops = [place for place in drops if not any(place[:n] in anew for n in range(1, len(place)))]
    return _made(draft, sets, drops), []


def _made(draft: dict[str, Any], sets: list[tuple[Place, Any]], drops: list[Place]) -> dict[str, Any]:
    out = copy.deepcopy(draft)
    for place, value in sorted(sets, key=lambda s: [str(p).zfill(6) for p in s[0]]):
        holder = holder_of(out, place)
        if isinstance(holder, list) and place[-1] == len(holder):
            holder.append(value)
        else:
            holder[place[-1]] = value
    for place in sorted(drops, key=lambda d: [str(p).zfill(6) for p in d], reverse=True):
        holder, last = holder_of(out, place), place[-1]
        if isinstance(holder, dict):
            holder.pop(last, None)
        elif isinstance(last, int):
            del holder[last]
    return out


def shown(draft: dict[str, Any], paths: Collection[str]) -> str:
    """What the draft has at each of these places, a line each."""
    lines = []
    for path in dict.fromkeys(paths):
        place = place_of(path)
        value = _there(draft, place) if place else None
        if value not in (None, "", [], {}):
            text = text_of(value)
            lines.append(f"{path}: {shortened(text, SHOWN_CHARS)}")
    return "\n".join(lines)
