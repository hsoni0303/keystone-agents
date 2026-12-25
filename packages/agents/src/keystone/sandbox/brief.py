"""What the coding agent is told: how it works, and one task with its inputs and the answer asked for."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from keystone.core.fencing import FENCE_RULE, fence
from keystone.core.units import kind_of
from keystone.sandbox.contract import CLEANING, FILTERS, NOTES, Contract
from keystone.sandbox.session import Input

SYSTEM = f"""\
You answer one data task by writing Python. Each step is one call of your tool python; its code runs in a sandbox at \
once, and you see what it printed and the value of its last line. Everything the code makes stays for the next step.

What the code has:
- each input as a pandas DataFrame, already loaded under its name
- pd, np and duckdb; pulp for optimisation, solved with pulp.HiGHS(msg=False); print(model) shows its goal and every \
limit as the solver reads them
- sql("select ... from name"): DuckDB over the inputs and your DataFrames, by their names; returns a DataFrame
- final_answer(name=value, ...): a function in the code that hands in the answer and ends the task
There is no network, and nothing can be installed.

How to work:
1. The first step has shown the inputs: use them by name, and don't look at them again. A simple task takes one step, \
a hard one a few; each step has {{step_s}} seconds.
2. Every figure in the answer is worked out from the inputs. Never type a figure of your own into the code, neither a \
guess nor one copied from what was printed. If the task needs a number that neither the inputs nor the person gives, \
say so in {NOTES}.
3. Mind empty values, and repeated keys before a join. Leave rows out only when the task says so or they can't be \
used, and put right only what the answer rests on. Record each step that leaves rows out in {FILTERS} and each one \
that puts values right in {CLEANING}, the rows counted by the code.
4. Print totals, counts and single values. A DataFrame of more than {{show_rows}} rows prints as its columns.
5. Work the answer out once and hand it in in the same step, with exactly the parts asked for. Code checks it then; a \
second method or a recount only costs steps.
6. Open each step's code with one comment that says what it does, in plain words and without the names in the code: \
the person who asked sees it while it runs. Example: # Matching each volunteer to the shifts they can work

{FENCE_RULE}"""  # noqa: S608 - a prompt, not a query


def system_prompt(show_rows: int, step_s: int) -> str:
    return SYSTEM.replace("{show_rows}", str(show_rows)).replace("{step_s}", str(step_s))


HINTS = {
    "percent": "12.5 means 12.5%", "points": "percentage points", "ratio": "0.125 means 12.5%", "date": "YYYY-MM-DD",
    "text": "a text", "count": "a whole number"}


def _unit(unit: str) -> str:
    hint = HINTS.get(kind_of(unit))
    return f"{unit}, {hint}" if hint else unit


def _inputs(inputs: Mapping[str, Input]) -> str:
    """The inputs by name: how many rows each has and whether that is all, and the unit and meaning of its columns.
    What is in them the first step shows."""
    parts = []
    for name, given in inputs.items():
        whole = "every row there is" if given.complete else "cut: more rows exist and are not here"
        parts.append(f"- {name}: {len(given.rows):,} rows ({whole}), from {given.source}; columns:")
        for c in dict.fromkeys(c for row in given.rows for c in row):
            unit = f" ({_unit(given.units[c])})" if c in given.units else ""
            means = f": {given.meanings[c]}" if c in given.meanings else ""
            parts.append(f"    {c}{unit}{means}")
    listing = "\n".join(parts)
    return fence(listing, "the inputs", "data") if any(i.outside for i in inputs.values()) else listing


def first_look(inputs: Iterable[str]) -> str:
    """The code of the step that is run before the model is asked: it shows the inputs. Seen this way, as names in use
    and not as text in the task, they are used and not typed again."""
    return "\n".join(f"print('{name}:', {name}, sep='\\n')" for name in inputs)


def brief(question: str, asked_by_person: str, inputs: Mapping[str, Input], contract: Contract,
          data_tools: str = "") -> str:
    """The task as the coding agent reads it. `data_tools` lists what it can fetch."""
    parts = [f"- {name}: one value ({_unit(unit)})" for name, unit in contract.figures.items()]
    if contract.rows:
        columns = "; ".join(f"{name} ({_unit(unit)})" for name, unit in contract.rows.items())
        parts.append(f"- rows: a DataFrame with exactly these columns: {columns}")
    parts += ["And only where there is something to say:",
              f'- {FILTERS}: [{{"step": "<which rows were kept>", "rows_in": len(before), "rows_out": len(after)}}]',
              f'- {CLEANING}: [{{"step": "<what was put right>", "rows_affected": int(changed.sum())}}]',
              f"- {NOTES}: a list of short sentences on what had to be assumed, without what those two say"]
    about = f"\nIt is part of answering what the person asked: {asked_by_person}\n" if asked_by_person else ""
    given = f"\nInputs:\n{_inputs(inputs)}\n" if inputs else ""
    more = (f"\nWhat the inputs lack can be read with fetch(tool, argument=value, ...), which returns every row as a "
            f"DataFrame:\n{data_tools}\n") if data_tools else ""
    return (f"Task: {question}\n{about}{given}{more}\nHand in with final_answer(...):\n"
            + "\n".join(parts))
