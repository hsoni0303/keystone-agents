"""Marks of the names a step left behind, to tell whether the same step made the same when it ran once more in another
sandbox. Each name has two: one that changes with anything in its value, and one that doesn't see the order of a table's
rows. Of what can't be compared (a solver's model, a connection) only the kind counts, and of what is too large only the
size. This file runs in the sandbox, beside `step.py`."""

import hashlib
import inspect
import json

import numpy as np
import pandas as pd

MOST = 2_000_000
"""Values looked at after one step: about half a second's work."""
DIGITS = 12
"""Threads that add up in another order change the digits after these."""


def marks_of(space):
    return Marks().of(space)


class Marks:
    def __init__(self):
        self.room = MOST

    def of(self, space):
        found = {}
        for name, value in space.items():
            if name.startswith("__") or inspect.ismodule(value):
                continue
            try:
                found[name] = self.table(value) or [short(json.dumps(self.plainly(value)).encode())] * 2
            except Exception:
                found[name] = [type(value).__name__] * 2
        return found

    def table(self, value):
        """The marks of a table, a column or an array; None for anything else."""
        if isinstance(value, np.ndarray):
            frame = pd.DataFrame({"values": value.reshape(-1)})
        elif isinstance(value, pd.DataFrame):
            frame = value
        elif isinstance(value, (pd.Series, pd.Index)):
            frame = value.to_frame()
        else:
            return None
        head = f"{type(value).__name__} {value.shape} {[*map(str, frame.columns)]} {[*map(str, frame.dtypes)]}"
        self.room -= frame.size
        if self.room < 0:
            return [short(head.encode())] * 2
        try:
            rows, places = hashes(frame), hashes(frame.index.to_frame(index=False))
        except TypeError:  # lists or dicts in its cells
            return [short(json.dumps([head, self.plainly(frame.to_dict("list"))]).encode())] * 2
        return [short(head.encode() + rows.tobytes() + places.tobytes()), short(f"{head} {rows.sum()}".encode())]

    def plainly(self, value):
        """A value as JSON has it."""
        if isinstance(value, float):
            return f"{value:.{DIGITS}g}"
        if isinstance(value, (str, int, type(None))):
            return value
        if hasattr(value, "isoformat"):
            return value.isoformat()
        if hasattr(value, "item") and getattr(value, "ndim", 0) == 0:
            return self.plainly(value.item())
        if isinstance(value, (dict, list, tuple, set, frozenset)):
            self.room -= len(value)
            if self.room < 0:
                return [type(value).__name__, len(value)]
        if isinstance(value, dict):
            return [[self.plainly(k), self.plainly(v)] for k, v in value.items()]
        if isinstance(value, (list, tuple)):
            return [self.plainly(v) for v in value]
        if isinstance(value, (set, frozenset)):
            return sorted(json.dumps(self.plainly(v)) for v in value)
        return self.table(value) or type(value).__name__


def short(content):
    return hashlib.blake2b(content, digest_size=8).hexdigest()


def hashes(frame):
    """One number for each row."""
    whole = pd.DataFrame({n: rounded(frame.iloc[:, n]) for n in range(frame.shape[1])})
    return pd.util.hash_pandas_object(whole, index=False).to_numpy()


def rounded(column):
    """A column whose decimal numbers have no digits that chance decides."""
    if column.dtype.kind != "f":
        return column.reset_index(drop=True)
    part, power = np.frexp(column.to_numpy(dtype=float, na_value=np.nan))
    return pd.Series(np.ldexp(np.round(part, DIGITS), power))
