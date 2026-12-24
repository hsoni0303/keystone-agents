"""References: `{sales1.p1.rows[2].price}` names a held figure. Every reader of a reference (reports, answers,
artifacts, mail, the stream) resolves it here.

A reference starts with a result id, possibly under call ids (`research1.web1.p2`), then fields (`.total`) and row
numbers (`[3]`). The longest leading run of ids that names a held result is the result; the rest is a path into its
value.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from keystone.core.ids import is_id_segment
from keystone.core.results import ListInfo, Result, Results
from keystone.core.units import TIME_KINDS, is_number, kind_of

BRACED = re.compile(r"\{([^{}\n]+)\}")
"""Everything a text puts in braces: it is shown as what it names, so it is checked too, whatever it looks like."""
REFERENCE = re.compile(r"\{([a-z][a-z_]*\d+(?:[.\[][^{}\n]*)?)\}")
"""What names a result: an id, and a path into it (a column's name may have spaces)."""
OPENED = re.compile(r"\{(?P<ref>[a-z][a-z_]*\d+[.\[][\w.\[\]]*)(?![^{}\n]*\})")
"""A reference whose brace is never closed, as in "({s1.passages[0].text])"."""
_TOKEN = re.compile(r"\[(\d+)\]|\.?([^.\[\]]+)")

Token = str | int


def bare(ref: str) -> str:
    """A reference without its braces, as people and models write it with or without them."""
    return ref.strip("{} \t\n")


def braced(ref: str) -> str:
    return "{" + bare(ref) + "}"


def tokens(ref: str) -> list[Token]:
    """`sales1.p1.rows[2].price` -> ['sales1', 'p1', 'rows', 2, 'price']."""
    return [int(i) if i else k for i, k in _TOKEN.findall(bare(ref))]


def path_text(keys: list[Token]) -> str:
    return "".join(f"[{k}]" if isinstance(k, int) else f".{k}" for k in keys).lstrip(".")


def ref_to(result_id: str, keys: list[Token]) -> str:
    """The reference to a place in a held result: `p1.rows[2].price`; `p1[2].price` where the result is a list."""
    return result_id + ("." if keys and isinstance(keys[0], str) else "") + path_text(keys)


def field_path(keys: list[Token]) -> str:
    """A path without row numbers: ['rows', 2, 'price'] -> 'rows.price' (how units and meanings are keyed)."""
    return ".".join(k for k in keys if isinstance(k, str))


def find_result(ref: str, results: Results) -> tuple[Result, list[Token]] | None:
    """The result a reference names and the path into it."""
    keys = tokens(ref)
    heads = 0
    while heads < len(keys) and isinstance(keys[heads], str) and is_id_segment(str(keys[heads])):
        heads += 1
    for n in range(heads, 0, -1):
        rid = ".".join(str(k) for k in keys[:n])
        if (found := results.get(rid)) is not None:
            return found, keys[n:]
    return None


def _step(node: Any, keys: list[Token], i: int) -> tuple[Any, int] | None:
    """One step down `keys` from `node`; returns the new node and how many keys it used."""
    key = keys[i]
    if isinstance(node, dict) and isinstance(key, str):
        if key in node:
            return node[key], 1
        for end in range(len(keys), i + 1, -1):
            run = keys[i:end]
            if all(isinstance(k, str) for k in run) and (joined := ".".join(str(k) for k in run)) in node:
                return node[joined], end - i
        return None
    if isinstance(node, list) and isinstance(key, int):
        return (node[key], 1) if -len(node) <= key < len(node) else None
    if isinstance(node, list) and isinstance(key, str):
        column = [row.get(key) for row in node if isinstance(row, dict)]
        return (column, 1) if column and any(key in row for row in node if isinstance(row, dict)) else None
    return None


def unit_of(result: Result, keys: list[Token]) -> str | None:
    """A figure's unit: by its exact path, by its field path, by the longest end of it, then by its last name."""
    units = result.units
    if not units:
        return None
    exact, field = path_text(keys), field_path(keys)
    if exact in units:
        return units[exact]
    if field in units:
        return units[field]
    names = field.split(".") if field else []
    for start in range(1, len(names)):
        if (tail := ".".join(names[start:])) in units:
            return units[tail]
    return next((units[n] for n in reversed(names) if n in units), units.get("") if not names else None)


@dataclass(frozen=True)
class Resolved:
    ref: str
    value: Any
    unit: str | None
    result: Result
    path: list[Token]

    @property
    def is_figure(self) -> bool:
        number = is_number(self.value)
        return number or kind_of(self.unit) in TIME_KINDS

    @property
    def is_list(self) -> bool:
        return isinstance(self.value, list)

    @property
    def meaning(self) -> str | None:
        field = field_path(self.path)
        return self.result.meanings.get(field) or self.result.meanings.get(field.rsplit(".", 1)[-1])


def resolve(ref: str, results: Results) -> Resolved | None:
    """What a reference names, or None when it names nothing held. A group holding one value names that value."""
    found = find_result(ref, results)
    if found is None:
        return None
    result, keys = found
    node: Any = result.value
    walked: list[Token] = []
    i = 0
    while i < len(keys):
        step = _step(node, keys, i)
        if step is None:
            return None
        node, used = step
        joined = keys[i : i + used]
        walked.append(".".join(str(k) for k in joined) if used > 1 else joined[0])
        i += used
    while isinstance(node, dict) and len(node) == 1:
        only_key, only = next(iter(node.items()))
        if isinstance(only, dict | list):
            break
        walked.append(only_key)
        node = only
    return Resolved(ref=bare(ref), value=node, unit=unit_of(result, walked), result=result, path=walked)


def list_units(found: Resolved, columns: Iterable[str]) -> dict[str, str]:
    """The units of a held list's columns."""
    return {c: u for c in columns if (u := unit_of(found.result, [*found.path, 0, c]))}


def list_meanings(found: Resolved, columns: Iterable[str]) -> dict[str, str]:
    """What the columns of a held list mean, where that is known."""
    cells = {c: Resolved(found.ref, None, None, found.result, [*found.path, 0, c]) for c in columns}
    return {c: meaning for c, cell in cells.items() if (meaning := cell.meaning)}


def list_info(found: Resolved) -> ListInfo | None:
    """What is known about the rows of a held list, or of the list a column is taken from: how many came back, and how
    many there are."""
    lists = found.result.lists
    known = lists.get(".".join(str(k) for k in found.path if isinstance(k, str)))
    column = known is None and found.path and all(isinstance(k, str) for k in found.path)
    return lists.get(".".join(map(str, found.path[:-1]))) if column else known


def is_whole(found: Resolved, *, top: str | None = None) -> bool:
    """Whether a held list has every row its source had. For the most or the least, the `top` rows of a list ranked
    that way are enough."""
    info = list_info(found)
    return info is None or info.complete or (top is not None and info.first == top)


def unresolved_reason(ref: str, results: Results) -> str:
    """Why a reference names nothing, phrased so the model can write it again."""
    ref = bare(ref)
    found = find_result(ref, results)
    if found is None:
        held = ", ".join(sorted(results.ids())[:40]) or "none"
        return f"{{{ref}}} names no result you hold (held: {held})"
    result, _ = found
    if isinstance(result.value, dict):
        fields = ", ".join(sorted(map(str, result.value))[:40])
        return (f"{{{ref}}} names nothing in {result.id}: its fields are {fields} "
                f"(a row as <list>[i].<field>, a column as <list>.<field>)")
    return f"{{{ref}}} names nothing in {result.id}"


def find_all(text: str) -> list[str]:
    """Every reference written in a text, in order."""
    return [m.group(1) for m in REFERENCE.finditer(text)]


def strings(node: Any) -> Iterator[str]:
    """Every text inside a held value (not its keys)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


def with_strings(node: Any, change: Callable[[str], Any]) -> Any:
    """The same value with every text in it (not its keys) changed."""
    if isinstance(node, dict):
        return {key: with_strings(value, change) for key, value in node.items()}
    if isinstance(node, list):
        return [with_strings(value, change) for value in node]
    return change(node) if isinstance(node, str) else node


def source_address(found: Resolved) -> tuple[str, int | None] | None:
    """Where a cited stretch of outside text (a page's passage, a search snippet) can be read: the address held
    beside it, or the file's name and its page. A reader wants the source there, not the whole stretch pasted into a
    sentence."""
    if found.result.kind == "text":
        return str(found.result.value.get("from")), None
    if not found.result.outside or not {"passages", "snippet"} & set(found.path):
        return None
    node, address, page = found.result.value, None, None
    for key in [*found.path, None]:
        if isinstance(node, dict):
            address = node.get("url") or node.get("file") or address
            page = node.get("page") or page
        try:
            node = node[key] if key is not None else None
        except (KeyError, IndexError, TypeError):
            break
    return (str(address), page) if address else None


def cited_results(refs: list[str], results: Results) -> list[Result]:
    """The distinct results a set of references cite, in first-cited order."""
    seen: dict[str, Result] = {}
    for ref in refs:
        found = find_result(ref, results)
        if found and found[0].id not in seen:
            seen[found[0].id] = found[0]
    return list(seen.values())


def held_for(ref: str, results: Results) -> Result | None:
    """The held result a reference points into."""
    found = find_result(ref, results)
    return found[0] if found else None


def rests_on(result: Result, results: Results) -> list[Result]:
    """The result and every held one it was worked out from (the references in its arguments), each once. A member's
    result names its own, so `sales1.p2` made from `{p1.total}` rests on `sales1.p1`."""
    out: dict[str, Result] = {}
    todo = [result]
    while todo:
        one = todo.pop(0)
        if one.id in out:
            continue
        out[one.id] = one
        call = one.id.rpartition(".")[0]
        for text in strings(one.args):
            for ref in (*BRACED.findall(text), text):
                used = held_for(f"{call}.{ref.strip('{}')}" if call else ref, results)
                todo += [used] if used is not None else []
    return list(out.values())
