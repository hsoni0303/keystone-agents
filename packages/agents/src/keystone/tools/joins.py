"""Joining two held lists on a key."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from keystone.core.errors import KeystoneError
from keystone.core.units import is_number
from keystone.tools.rows import UNIT, Row, Table, columns_of, key_of


def join(left: Table, right: Table, key: str, right_key: str, *, columns: Sequence[str] | None = None,
         rename: dict[str, str] | None = None, keep_both: bool = False, absent_as_zero: bool = False
         ) -> tuple[list[Any], list[Any]]:
    """Give each row of `left` the columns of the row of `right` with the same key. Every left row stays; `keep_both`
    adds a row for each key only `right` has; `absent_as_zero` puts 0 where a list lacks the row. Returns the keys
    only `left` has and those only `right` has."""
    left.check([key])
    wanted = list(columns) if columns is not None else [c for c in columns_of(right.rows) if c != right_key]
    right.check([right_key, *wanted, *(rename or {})])
    named = {c: (rename or {}).get(c, c) for c in wanted}
    known = columns_of(left.rows)
    if clash := [c for c, n in named.items() if n in known]:
        raise KeystoneError(f"both lists have a column '{clash[0]}'",
                            fix=f"name the columns to add without it, or rename it: {{'{clash[0]}': "
                                f"'other_{clash[0]}'}}")
    index: dict[str, Row] = {}
    nameless = 0
    for row in right.rows:
        if (k := key_of(row.get(right_key))) is None:
            nameless += 1
            continue
        if k in index:
            raise KeystoneError(f"'{right_key}' repeats in {{{right.source}}} (e.g. {row.get(right_key)!r})",
                                fix="group or filter that list to one row per key first")
        index[k] = row

    def numeric(table_: Table, column: str) -> bool:
        held = [r[column] for r in table_.rows if r.get(column) is not None]
        return bool(held) and all(map(is_number, held))

    def lacking(table_: Table, column: str) -> Any:
        return 0 if absent_as_zero and numeric(table_, column) else None

    def added(row: Row | None) -> Row:
        out = {n: row.get(c) if row is not None else lacking(right, c) for c, n in named.items()}
        return out | {UNIT + n: row[UNIT + c] for c, n in named.items() if row is not None and UNIT + c in row}

    seen = {key_of(r.get(key)) for r in left.rows}
    only_left = [r.get(key) for r in left.rows if key_of(r.get(key)) not in index]
    only_right = [r[right_key] for k, r in index.items() if k not in seen]
    rows = [{**r, **added(index.get(key_of(r.get(key)) or ""))} for r in left.rows]
    if keep_both:
        rows += [{**{c: r[right_key] if c == key else lacking(left, c) for c in known}, **added(r)}
                 for k, r in index.items() if k not in seen]
    left.did.append(f"{len(left.rows) - len(only_left)} of {len(left.rows)} rows have a match by {key}"
                    + (f" = {right_key}" if right_key != key else "")
                    + (f"; {len(only_right)} keys only in the other list" + (" added" if keep_both else " left out")
                       if only_right else "")
                    + (f"; {nameless} rows of the other list have no {right_key} and are left out" if nameless else "")
                    + ("; a figure a list has no row for is 0, as you asked" if absent_as_zero else ""))
    left.rows = rows
    left.units.update({n: right.units[c] for c, n in named.items() if c in right.units})
    left.whole = left.whole and right.whole
    left.caveats += [c for c in right.caveats if c not in left.caveats]
    if keep_both and nameless:
        left.caveats.append(f"{nameless} rows of {right.source} have no {right_key} and are left out")
    return only_left, only_right
