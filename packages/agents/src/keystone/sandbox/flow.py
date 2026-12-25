"""Which numbers typed into the code can have reached the answer. The steps are followed in order, name by name: what
a name was made from goes with it into whatever is made from the name. A number in a side calculation that the answer
doesn't use is nobody's business; one in a limit of the model that was solved is, though the answer only reads the
variables. Where the code can't be followed, every number in it counts."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator
from contextlib import suppress
from fractions import Fraction
from typing import NamedTuple

from keystone.core.units import is_number

FINAL = "final_answer"
SETTINGS = frozenset({"n", "decimals", "axis", "ascending", "periods", "window", "random_state", "seed", "bins",
                      "q", "timeLimit", "time_limit", "min_periods", "digits", "threads", "indent"})
"""Arguments that steer how a function works; a number there is no figure."""
STEERING = frozenset({"head", "tail", "round", "nlargest", "nsmallest", "quantile", "range", "iloc", "sample",
                      "rolling", "shift", "rank", "arange", "reshape", "percentile", "nth", "limit", "fetch"})
"""Functions whose plain arguments do the same. What a data tool is asked for is held with what it returned."""
DATES = frozenset({"date", "datetime", "Timestamp", "datetime64"})
"""What makes a day of its year, month and day: written out, that is a date and no figure, as '2026-03-02' is."""
DYNAMIC = frozenset({"exec", "eval", "globals", "locals", "setattr", "vars"})
HARMLESS = frozenset({"print", "len", "str", "repr", "sorted", "sum", "min", "max", "set", "list", "dict", "tuple",
                      "round", "isinstance", "display", "any", "all", "enumerate", "zip", "abs", "int", "float"})
"""Functions that leave their arguments as they were."""
CHANGES = frozenset({"append", "extend", "insert", "update", "setdefault", "remove", "pop", "register", "put"})
"""Methods that change what they are called on; so do those that start with add or set, and any used as a statement."""
QUERIES = frozenset({"sql", "execute", "query"})
_SQL_FIGURE = re.compile(r"[*/+-]\s*(\d+(?:\.\d+)?)\b|\b(\d+(?:\.\d+)?)\s*[*/+-]")
_SQL_QUOTED = re.compile(r"'[^']*'|--.*")
VARIABLES = frozenset({"LpVariable", "add_variable", "add_variable_dicts", "add_variable_dict"})
VARIABLE = "a solver's variable"
SOLVED = frozenset({"value", "varValue"})


FROM_TEXT = frozenset({"Decimal", "Fraction", "float", "int"})
"""What makes a number of a text: Decimal("0.21") types 0.21."""


class Step(NamedTuple):
    code: str
    finished: bool = True


def numbers(node: ast.AST) -> Iterator[float]:
    """The numbers in an expression that could end up in its value: not a position, a setting, or what something is
    compared with."""
    if isinstance(node, ast.Constant):
        if is_number(node.value):
            yield float(node.value)
        return
    if isinstance(node, ast.Compare):
        return
    parts = list(ast.iter_child_nodes(node))
    if isinstance(node, ast.Subscript):
        parts = [node.value]
    elif isinstance(node, ast.Call):
        if _called(node) in FROM_TEXT:
            yield from _in_texts(node.args)
        steers = _called(node) in STEERING or _is_date(node)
        parts = [node.func, *([] if steers else node.args),
                 *(k.value for k in node.keywords if k.arg not in SETTINGS and _called(node) != "fetch")]
    for part in parts:
        yield from numbers(part)


def _in_texts(args: Iterable[ast.expr]) -> Iterator[float]:
    for arg in args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            with suppress(ValueError, ZeroDivisionError, OverflowError):
                yield float(Fraction(arg.value))


def _is_date(call: ast.Call) -> bool:
    return _called(call) in DATES and len(call.args) >= 3 and all(isinstance(a, ast.Constant) for a in call.args)


def _called(call: ast.Call) -> str:
    return str(getattr(call.func, "attr", None) or getattr(call.func, "id", ""))


def _root(node: ast.AST) -> str | None:
    """The name an attribute, item or method call hangs on."""
    while isinstance(node, ast.Attribute | ast.Subscript | ast.Call):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _bound(node: ast.AST) -> set[str]:
    """Names that mean something of their own inside an expression: what it loops over, and a lambda's arguments. Where
    their values come from is in the expression too."""
    found: set[str] = set()
    for part in ast.walk(node):
        if isinstance(part, ast.comprehension):
            found |= {n.id for n in ast.walk(part.target) if isinstance(n, ast.Name)}
        elif isinstance(part, ast.Lambda):
            found |= {a.arg for a in ast.walk(part.args) if isinstance(a, ast.arg)}
    return found


def _tests(node: ast.AST) -> set[ast.AST]:
    """The comparisons that decide what happens or which rows stay, and so are no limits of a model."""
    found = [test for part in ast.walk(node) for test in (part.ifs if isinstance(part, ast.comprehension)
                                                          else [part.test] if isinstance(part, ast.IfExp) else [])]
    return {part for test in found for part in ast.walk(test) if isinstance(part, ast.Compare)}


def _local(function: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> set[str]:
    parts = list(ast.walk(function))
    shared = {name for p in parts if isinstance(p, ast.Global | ast.Nonlocal) for name in p.names}
    return {p.arg for p in parts if isinstance(p, ast.arg)} - shared \
        | {p.id for p in parts if isinstance(p, ast.Name) and isinstance(p.ctx, ast.Store)} - shared


class _Flow:
    def __init__(self) -> None:
        self.effects: dict[str, set[str]] = {}
        self.touched: set[str] = set()
        self.made: dict[str, set[object]] = {}
        self.holders: dict[str, set[str]] = {}
        self.solved: dict[str, set[str]] = {}
        self.typed: dict[float, None] = {}
        self.answer: set[object] | None = None
        self.lost = False

    def read(self, name: str) -> set[object]:
        """What a name was made from; a solver's variable also from the model that was solved last with it in, which
        decided its value, or from every model it is in when that can't be told."""
        found = set(self.made.get(name, ()))
        for model in self.solved.get(name) or self.holders.get(name) or ():
            found |= self.made.get(model, set())
        return found

    def reads(self, node: ast.AST) -> set[object]:
        found: set[object] = set(numbers(node))
        solved = any(isinstance(p, ast.Attribute) and p.attr in SOLVED for p in ast.walk(node))
        own, tests = _bound(node), _tests(node)
        for part in ast.walk(node):
            if isinstance(part, ast.Name) and part.id not in own:
                found |= self.read(part.id)
                self.lost |= part.id in DYNAMIC
            elif isinstance(part, ast.Attribute) and part.attr in VARIABLES:
                found.add(VARIABLE)
            elif isinstance(part, ast.Compare) and part not in tests:
                found |= self._limits(part)
            elif isinstance(part, ast.Call) and _called(part) in QUERIES:
                for text in (t.value for t in ast.walk(part) if isinstance(t, ast.Constant)):
                    if isinstance(text, str):
                        found |= self._in_query(text)
            if isinstance(part, ast.Name) and part.id in VARIABLES:
                found.add(VARIABLE)
        return found - {VARIABLE} if solved else found

    def _limits(self, test: ast.Compare) -> set[object]:
        """Comparing a solver's variables makes a limit of the model, and its numbers are figures."""
        parts = list(ast.walk(test))
        if any(isinstance(p, ast.Attribute) and p.attr in SOLVED for p in parts) \
                or not any(isinstance(p, ast.Name) and VARIABLE in self.made.get(p.id, ()) for p in parts):
            return set()
        figures = [n for side in (test.left, *test.comparators) for n in numbers(side)]
        self.typed |= dict.fromkeys(figures)
        return set(figures)

    def _in_query(self, text: str) -> set[object]:
        """The names a query reads, and the numbers it reckons with."""
        text = _SQL_QUOTED.sub(" ", text)
        figures = [float(before or after) for before, after in _SQL_FIGURE.findall(text)]
        self.typed |= dict.fromkeys(figures)
        return set(figures).union(*(self.read(word) for word in re.findall(r"[A-Za-z_]\w*", text)))

    def assign(self, target: ast.AST, value: set[object], sure: bool) -> None:
        if isinstance(target, ast.Tuple | ast.List):
            for part in target.elts:
                self.assign(part, value, sure)
        elif isinstance(target, ast.Starred):
            self.assign(target.value, value, sure)
        elif isinstance(target, ast.Name):
            self.touched.add(target.id)
            if sure:
                for held in [v for v, models in self.holders.items() if target.id in models]:
                    if target.id in (self.solved.get(held) or self.holders[held]):
                        self.made.setdefault(held, set()).update(self.made.get(target.id, ()))
                    self.holders[held].discard(target.id)
                    self.solved.get(held, set()).discard(target.id)
                self.made[target.id] = set(value)
                self.holders.pop(target.id, None)
                self.solved.pop(target.id, None)
            else:
                self.made.setdefault(target.id, set()).update(value)
        elif (root := _root(target)) is not None:
            self.touched.add(root)
            self.made.setdefault(root, set()).update(value)

    def _change(self, name: str, node: ast.AST, value: set[object]) -> None:
        """`name` takes in what `node` is made of; a model takes in the variables it will decide."""
        self.touched.add(name)
        self.made.setdefault(name, set()).update(value)
        for part in ast.walk(node):
            if isinstance(part, ast.Name) and part.id != name and VARIABLE in self.made.get(part.id, ()):
                self.holders.setdefault(part.id, set()).add(name)

    def _solve(self, model: str, sure: bool) -> None:
        for held in (v for v, models in self.holders.items() if model in models):
            before = self.solved.get(held) or self.holders[held]
            self.solved[held] = {model} if sure else before | {model}

    def calls(self, node: ast.AST, control: set[object], sure: bool) -> None:
        """What calls inside a statement do to the names they are given."""
        for call in (c for c in ast.walk(node) if isinstance(c, ast.Call)):
            if _called(call) == FINAL:
                parts = [*call.args, *(k.value for k in call.keywords if k.arg != "notes")]
                self.answer = set(control).union(*(self.reads(p) for p in parts))
                continue
            owner = _root(call.func) if isinstance(call.func, ast.Attribute) else None
            if owner is not None and _called(call) == "solve":
                self._solve(owner, sure)
            changes = _called(call) in CHANGES or _called(call).startswith(("add", "set")) \
                or any(k.arg == "inplace" for k in call.keywords) or getattr(node, "value", None) is call
            if owner in self.made and changes and not isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
                for part in (*call.args, *(k.value for k in call.keywords)):
                    self._change(str(owner), part, self.reads(part) | control)
            if isinstance(call.func, ast.Name) and call.func.id not in HARMLESS:
                value = self.reads(call) | control
                given = {p.id for p in call.args if isinstance(p, ast.Name) and p.id in self.made}
                for name in given | self.effects.get(call.func.id, set()):
                    self._change(name, call, value)

    def block(self, body: Iterable[ast.stmt], control: set[object], sure: bool) -> None:
        for statement in body:
            self.statement(statement, control, sure)

    def statement(self, s: ast.stmt, control: set[object], sure: bool) -> None:
        if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            self._function(s, control, sure)
        elif isinstance(s, ast.For | ast.AsyncFor | ast.While | ast.If):
            self._branch(s, control, sure)
        elif isinstance(s, ast.With | ast.AsyncWith):
            for item in s.items:
                if item.optional_vars is not None:
                    self.assign(item.optional_vars, self.reads(item.context_expr) | control, sure)
            self.block(s.body, control, sure)
        elif isinstance(s, ast.Try | ast.TryStar):
            for body in (s.body, *(h.body for h in s.handlers), s.orelse, s.finalbody):
                self.block(body, control, False)
        elif isinstance(s, ast.Match):
            for case in s.cases:
                self.block(case.body, control | self.reads(s.subject), False)
        else:
            self._plain(s, control, sure)

    def _function(self, s: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, control: set[object],
                  sure: bool) -> None:
        """A function stands for all its body is made of. Its own names end with it; what it changes outside it
        changes again, with what it is given, wherever it is called."""
        local = _local(s)
        made, holders = dict(self.made), dict(self.holders)
        outer, self.touched = self.touched, set()
        for name in local:
            self.made.pop(name, None)
            self.holders.pop(name, None)
        self.block(s.body, control, False)
        inside = control.union(*map(self.reads, s.body))
        self.effects[s.name] = self.touched - local
        self.touched = outer | self.effects[s.name]
        for name in local:
            for kept, now in ((made, self.made), (holders, self.holders)):
                now.pop(name, None)
                if name in kept:
                    now[name] = kept[name]  # type: ignore[assignment]
        self.assign(ast.Name(s.name), inside, sure)

    def _branch(self, s: ast.For | ast.AsyncFor | ast.While | ast.If, control: set[object], sure: bool) -> None:
        """A part that may run once, never, or again with what it made itself."""
        within = control | (self.reads(s.iter) if isinstance(s, ast.For | ast.AsyncFor)
                            else self.reads(ast.IfExp(s.test, ast.Constant(None), ast.Constant(None))))
        for again in range(1 if isinstance(s, ast.If) else 2):
            if isinstance(s, ast.For | ast.AsyncFor):
                self.assign(s.target, within, sure and not again)
            self.block(s.body, within, False)
        self.block(s.orelse, within, False)

    def _plain(self, s: ast.stmt, control: set[object], sure: bool) -> None:
        self.calls(s, control, sure)
        if isinstance(s, ast.Assign):
            value = self.reads(s.value) | control
            for target in s.targets:
                self.assign(target, value, sure)
        elif isinstance(s, ast.AnnAssign) and s.value is not None:
            self.assign(s.target, self.reads(s.value) | control, sure)
        elif isinstance(s, ast.AugAssign) and (name := _root(s.target)) is not None:
            self._change(name, s.value, self.reads(s.value) | control)


def typed_numbers(steps: Iterable[Step], allowed: set[float]) -> list[str]:
    """The figures typed into the code that can have reached its answer and have no source. A step that failed may
    have stopped anywhere, so what it says it replaced may still be there."""
    flow = _Flow()
    for step in steps:
        try:
            tree = ast.parse(step.code)
        except SyntaxError:
            continue
        flow.typed |= dict.fromkeys(numbers(tree))
        flow.block(tree.body, set(), step.finished)
    reached = flow.typed if flow.answer is None or flow.lost else [n for n in flow.typed if n in flow.answer]
    return [f"{n:g}" for n in reached if n not in allowed]
