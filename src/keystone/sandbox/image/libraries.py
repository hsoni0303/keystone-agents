"""How pandas, PuLP and the libraries that use many cores behave for a model's code: what a table prints as, what an
error says beyond its own words, and which mistakes are not passed over without a word. Sent into the sandbox with
`step.py`; it must not import keystone."""

import difflib
import functools
import inspect
import os
import random
import traceback
from pathlib import Path

MOST_COLUMNS = 40
SAMPLE_ROWS = 3
CELL_CHARS = 100


def profile(frame):
    """What a DataFrame prints as: its shape and columns, not its rows."""
    lines = [f"DataFrame of {len(frame):,} rows"]
    for column in frame.columns:
        values = frame[column]
        examples = ", ".join(str(v)[:40] for v in values.dropna().head(SAMPLE_ROWS).tolist())
        empty = int(values.isna().sum())
        lines.append(f"  {column}: {values.dtype}{f', {empty:,} empty' if empty else ''}; e.g. {examples}")
    return "\n".join(lines[:60])


def print_small(show_rows):
    """Tables of more than `show_rows` rows print as their columns: rows belong in the data, not in the reply."""
    import pandas as pd

    pd.set_option("display.max_columns", None, "display.width", 250, "display.max_rows", None)
    whole, column = pd.DataFrame.to_string, pd.Series.to_string
    pd.DataFrame.to_string = lambda self, *a, **k: whole(self, *a, **{"max_colwidth": CELL_CHARS, **k}) \
        if len(self) <= show_rows else profile(self)
    pd.Series.to_string = lambda self, *a, **k: column(self, *a, **k) if len(self) <= show_rows \
        else profile(self.to_frame(self.name or "values"))
    for kind in (pd.DataFrame, pd.Series):
        kind.__repr__ = kind.__str__ = lambda self: self.to_string()


def hint(exc, space):
    """How to put right the mistakes made most: a column that isn't there, and a column read as an attribute."""
    import pandas as pd

    frames = {name: value for name, value in space.items() if isinstance(value, pd.DataFrame) and name[0] != "_"}
    if isinstance(exc, KeyError) and exc.args and raised_in_pandas(exc):
        wanted = str(exc.args[0])
        having = {n: close(wanted, f) for n, f in frames.items() if close(wanted, f)}
        shown = having or {n: [str(c) for c in f.columns[:MOST_COLUMNS]] for n, f in list(frames.items())[-3:]}
        return (f". {'Columns close to it' if having else 'The columns there are'}: "
                + "; ".join(f"{name}: {', '.join(columns)}" for name, columns in shown.items())) if shown else ""
    held, name = getattr(exc, "obj", None), str(getattr(exc, "name", ""))
    if isinstance(exc, AttributeError) and isinstance(held, pd.DataFrame):
        columns = close(name, held) or [str(c) for c in held.columns[:MOST_COLUMNS]]
        return f". The DataFrame has no such column or method; it has: {', '.join(columns)}"
    method = str(getattr(held, "__name__", ""))
    if isinstance(exc, AttributeError) and callable(held) and hasattr(pd.DataFrame, method):
        return f". Here .{method} is a method of pandas, not your column: read the column as frame['{method}']"
    return ""


def close(wanted, frame):
    """The columns of `frame` whose names are nearly `wanted`."""
    columns = {str(c).lower(): str(c) for c in frame.columns}
    return [columns[c] for c in difflib.get_close_matches(wanted.lower(), columns, n=3)]


def raised_in_pandas(exc):
    """Whether a lookup failed in pandas; else it was one in a dict of the code's own."""
    return any("pandas" in Path(f.filename).parts for f in traceback.extract_tb(exc.__traceback__))


def few_cores(most):
    """Keep to a few of the machine's cores: libraries start a thread for each one they see, and the limit on
    processes ends them."""
    usable = sorted(os.sched_getaffinity(0))
    os.sched_setaffinity(0, random.sample(usable, min(most, len(usable))))


def strict_pulp():
    """Two things PuLP does without a word. It takes any text as a variable's category: 'binary' for 'Binary' makes an
    unbounded number, and a plan that exists comes back as infeasible; here case doesn't matter, and an unknown word
    is an error. And when a model has no solution it leaves zeros in the variables, also in those another model shares
    and had solved; here they have no value then, so reading them fails."""
    import pulp

    made, known = pulp.LpVariable.__init__, {c.lower(): c for c in ("Continuous", "Integer", "Binary")}
    takes = inspect.signature(made)

    def checked(*args, **settings):
        given = takes.bind(*args, **settings)
        cat = given.arguments.get("cat", "Continuous")
        if str(cat).lower() not in known:
            raise ValueError(f"no category {cat!r} for a variable: use {', '.join(known.values())}")
        given.arguments["cat"] = known[str(cat).lower()]
        made(*given.args, **given.kwargs)

    solve = pulp.LpProblem.solve

    def solved(self, *args, **settings):
        status = solve(self, *args, **settings)
        if self.sol_status not in (1, 2):
            for variable in self.variables():
                variable.varValue = None
        return status

    if not hasattr(made, "__wrapped__"):
        pulp.LpVariable.__init__ = functools.wraps(made)(checked)
        pulp.LpProblem.solve = functools.wraps(solve)(solved)
