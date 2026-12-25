"""Runs a model's code, as the kernel behind a notebook does: one process for the whole task, so what a step makes
(data, a solver's model, an open connection) is there for the next. This file, `libraries.py` and `marks.py` are sent
into the sandbox and run there, on the image's Python: they must not import keystone.

    step.py serve <n>            the process that runs the code; its first message is number n
    step.py wait <n> <seconds>   start it if need be, let it go on to message n, wait for that, and say how it went:
                                 `ready` (and on the next line the message, when it is short), `late` (it did not
                                 stop in time), or that the process is gone and its names with it: `memory` (the
                                 kernel ended it for using too much) or `ended`

Files beside this one: `ask-<n>.json` is what to do, by its `do`:
    warm     load what every task needs, before there is one
    step     run {code}, `fresh` without the names made so far
    again    run {steps} once more in a space of their own, for the answer they come to
    repeat   run {steps} that another sandbox had finished, with what they had `fetched` there
`say-<n>.json` is what came of it ({"logs", "output", "error", "answer", "wanted", "opened", "late", "marks", "took",
"repeated"}), and `printed` what the running step has printed so far, for when it never gets to say. A step that calls
`fetch` says what it wants and finds it in `inputs/<name>.json`, or the reason why not in `inputs/<name>.refused`.
Numbers go up by one with every message, and `go-<n>` appears once everything message n needs is in place: a file is
there before all of it is written. The host treats everything written here as untrusted.

Steps give the same each time they are run as far as that can be had: the order of a set and the numbers of `random` and
`np.random` are the same in every process. What still differs (the clock, threads) shows in the marks of the names."""

import ast
import contextlib
import io
import json
import math
import os
import random
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUTS = HERE / "inputs"
PID = HERE / "pid"
PRINTED = HERE / "printed"
MOST_PRINTED = 100_000
SHORT = 200_000
"""Bytes of a message that is told at once and need not be fetched."""
POLL_S = 0.01
GRACE_S = 3
GIVEN = frozenset({"pd", "np", "duckdb", "sql", "fetch", "final_answer"})
"""Names every space has from the start."""
MEMORY_EVENTS = Path("/sys/fs/cgroup/memory.events")


class Finished(BaseException):
    """`final_answer` was called: the step stops there."""


class Refused(Exception):
    """`fetch` got no data."""


def plain(value):
    """`value` as JSON can carry it: numpy numbers, dates and missing values as Python's own."""
    import pandas as pd

    if isinstance(value, pd.DataFrame):
        value = value.reset_index() if value.index.name or isinstance(value.index, pd.MultiIndex) else value
        return [{str(k): plain(v) for k, v in row.items()} for row in value.to_dict("records")]
    if isinstance(value, pd.Series):
        return plain(value.to_list() if value.index.equals(pd.RangeIndex(len(value))) else value.to_dict())
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(v) for v in value]
    if hasattr(value, "isoformat"):
        return None if value is pd.NaT else value.isoformat()
    if hasattr(value, "item") and getattr(value, "ndim", 0) == 0:
        value = value.item()
    if value is pd.NA or (isinstance(value, float) and not math.isfinite(value)):
        return None
    if hasattr(value, "tolist"):
        return plain(value.tolist())
    return value if isinstance(value, (str, int, float, bool, type(None))) else str(value)


def load(name):
    """A staged list as a DataFrame."""
    import pandas as pd

    held = json.loads((INPUTS / f"{name}.json").read_text("utf-8"))
    frame = pd.DataFrame(held["rows"])
    for column in held["dates"]:
        if column in frame:
            frame[column] = pd.to_datetime(frame[column], errors="raise", format="ISO8601")
    return frame


def final_answer(**parts):
    """Hand in the answer, each part by the name the task gave it."""
    raise Finished(plain(parts))


class Printed(io.StringIO):
    """What a step prints, also written to a file as it comes: a step that has to be killed can't hand it over."""

    def __init__(self):
        super().__init__()
        self.file = PRINTED.open("w", encoding="utf-8")
        self.room = MOST_PRINTED

    def write(self, text):
        if self.room > 0:
            with contextlib.suppress(OSError):
                self.file.write(text[:self.room])
                self.file.flush()
            self.room -= len(text)
        return super().write(text)


class Kernel:
    """The names the code made, and the numbered messages to and from the host."""

    def __init__(self, number):
        self.number = number
        self.inputs = []
        self.opened = []
        self.busy = False
        self.space = {}
        self.got = {}
        """The names that what was fetched got, by what was asked for, in order."""
        self.replaying = None
        """`got` as it is still to come, while steps run that have fetched before."""
        self.waited = 0.0
        self.fetches = 0
        """How often this task has fetched, in other sandboxes too."""

    def begin(self):
        """Forget every name: the space holds what the code is given, and nothing else."""
        import duckdb
        import numpy as np
        import pandas as pd

        self.space.clear()
        self.space.update({"__name__": "__main__", "pd": pd, "np": np, "duckdb": duckdb, "sql": self.sql,
                           "fetch": self.fetch, "final_answer": final_answer})
        self.opened = []
        random.seed(0)
        np.random.seed(0)

    def give(self, words):
        """Load the inputs among `words` that the code doesn't have yet."""
        for name in self.inputs:
            if name in words and name not in self.space:
                self.space[name] = load(name)
                self.opened.append(name)

    def sql(self, query, **frames):
        """DuckDB SQL over the inputs and the DataFrames the code made, by their names."""
        import duckdb
        import pandas as pd

        words = set("".join(c if c.isalnum() or c == "_" else " " for c in query).split())
        self.give(words)
        known = {n: v for n, v in self.space.items() if n in words and isinstance(v, pd.DataFrame)}
        with duckdb.connect() as db:
            for name, frame in (known | frames).items():
                db.register(name, frame)
            return db.execute(query).df()

    def fetch(self, tool, **arguments):
        """Every row a data tool returns for these arguments, as a DataFrame."""
        key = json.dumps([tool, plain(arguments)], sort_keys=True)
        if self.replaying is None:
            self.fetches += 1
            name = f"fetched_{self.fetches}"
            self.say({"wanted": {"tool": tool, "arguments": plain(arguments), "name": name}})
            began = time.monotonic()
            self.go_on()
            self.waited += time.monotonic() - began
            self.got.setdefault(key, []).append(name)
        elif names := self.replaying.get(key):
            name = names.pop(0) if len(names) > 1 else names[0]
        else:
            raise Refused(f"{tool} was not asked this before")
        refused = INPUTS / f"{name}.refused"
        if refused.is_file():
            raise Refused(refused.read_text("utf-8"))
        if name not in self.opened:
            self.opened.append(name)
        return load(name)

    def replay(self):
        """From now on `fetch` gives what it gave before, in the same order."""
        self.replaying = {key: list(names) for key, names in self.got.items()}

    def go_on(self):
        """Wait until the host has put in place what the next message needs."""
        while not (HERE / f"go-{self.number}").is_file():
            time.sleep(POLL_S)

    def say(self, message):
        """Give the host message number `self.number`, whole or not at all."""
        written = HERE / "say.part"
        written.write_text(json.dumps({**message, "opened": self.opened}, allow_nan=False), "utf-8")
        self.number += 1
        written.rename(HERE / f"say-{self.number - 1}.json")

    def warm(self, asked):
        self.begin()
        self.say({})

    def step(self, asked):
        self.inputs, self.fetches = asked["inputs"], asked["fetches"]
        if asked["fresh"] or not self.space:
            self.begin()
        self.say(self.do(asked["code"], asked["max_chars"]))

    def repeat(self, asked):
        """Each step's result as it is this time; none after one that had to be stopped."""
        self.inputs = asked["inputs"]
        self.begin()
        for tool, arguments, name in asked["fetched"]:
            self.got.setdefault(json.dumps([tool, arguments], sort_keys=True), []).append(name)
        self.replay()
        done = []
        for code in asked["steps"]:
            done.append(self.do(code, asked["max_chars"]))
            if done[-1]["late"]:
                break
        self.replaying = None
        self.say({"repeated": done})

    def do(self, code, max_chars):
        """Run a step; returns what came of it."""
        from libraries import hint
        from marks import marks_of

        said = Printed()
        began, self.waited = time.monotonic(), 0.0
        made = {"logs": "", "output": None, "error": None, "answer": None, "late": False}
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            try:
                self.busy = True
                value = self.run(code)
                made["output"] = None if value is None else str(value)
            except Finished as done:
                made["answer"] = done.args[0]
            except BaseException as exc:
                made["error"] = trouble(exc) + hint(exc, self.space)
                made["late"] = isinstance(exc, KeyboardInterrupt)
            finally:
                self.busy = False
        said.file.close()
        made["logs"] = said.getvalue()
        size = len(made["logs"]) + len(made["output"] or "")
        if size > max_chars:
            made["logs"], made["output"] = "", None
            made["error"] = (f"the step printed {size:,} characters and may print {max_chars:,}: nothing of "
                             "it is shown. Print totals or a few values instead.")
        made["took"] = time.monotonic() - began - self.waited
        made["marks"] = marks_of({name: value for name, value in self.space.items() if name not in GIVEN})
        return made

    def again(self, asked):
        """Run steps once more from the start, apart from the names the code made, for the answer they come to. A step
        that fails leaves what it had made, as it did the first time."""
        import numpy as np

        kept, made = (self.space, self.opened), {"answer": None, "error": None}
        chance = random.getstate(), np.random.get_state()
        self.inputs, self.space = asked["inputs"], {}
        self.replay()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                self.busy = True
                self.begin()
                for code in asked["steps"]:
                    with contextlib.suppress(Exception):
                        self.run(code)
            except Finished as done:
                made["answer"] = done.args[0]
            except BaseException as exc:
                made["error"] = trouble(exc)
            finally:
                self.busy, self.replaying = False, None
        self.space, self.opened = kept
        random.setstate(chance[0])
        np.random.set_state(chance[1])
        self.say(made)

    def run(self, code):
        """Run the code; the value of a last line that is an expression comes back, as in a notebook."""
        tree = ast.parse(code, "<code>")
        self.give({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)})
        if "pulp" in code:
            from libraries import strict_pulp

            strict_pulp()
        last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
        exec(compile(tree, "<code>", "exec"), self.space)
        return eval(compile(ast.Expression(last.value), "<code>", "eval"), self.space) if last is not None else None

    def interrupt(self, *_):
        """Only a running step can be stopped; between steps there is nothing to stop."""
        if self.busy:
            raise KeyboardInterrupt


def trouble(exc):
    """The error and the lines of the model's own code it came through."""
    lines = [f"line {f.lineno}" for f in traceback.extract_tb(exc.__traceback__) if f.filename == "<code>"]
    where = f" ({', in '.join(lines)})" if lines else f" (line {exc.lineno})" if isinstance(exc, SyntaxError) else ""
    if isinstance(exc, KeyboardInterrupt):
        return f"the step ran out of time and was stopped{where}. The names made before that are kept."
    return f"{type(exc).__name__}: {str(exc)[:1500]}{where}"


def serve(number):
    sys.path.append(str(HERE))
    from libraries import few_cores, print_small

    kernel = Kernel(number)
    signal.signal(signal.SIGINT, kernel.interrupt)
    told = set()
    while True:
        kernel.go_on()
        request = json.loads((HERE / f"ask-{kernel.number}.json").read_text("utf-8"))
        for name, setting in (("cores", few_cores), ("show_rows", print_small)):
            if name in request and name not in told:
                setting(request[name])
                told.add(name)
        work = {"warm": kernel.warm, "step": kernel.step, "again": kernel.again, "repeat": kernel.repeat}
        work[request["do"]](request)


def running():
    """The serving process's id, or None when there is none."""
    try:
        pid = int(PID.read_text("utf-8"))
        state = Path(f"/proc/{pid}/stat").read_text("utf-8").rpartition(")")[2].split()[0]
    except (OSError, ValueError):
        return None
    return pid if state != "Z" else None


def killed():
    """How many processes here the kernel has ended for using too much memory; 0 where it can't be read."""
    with contextlib.suppress(OSError, ValueError, StopIteration):
        lines = MEMORY_EVENTS.read_text("utf-8").splitlines()
        return int(next(line.split()[1] for line in lines if line.startswith("oom_kill ")))
    return 0


def wait(number, seconds):
    said = HERE / f"say-{number}.json"
    pid, before = running(), killed()
    if pid is None:
        away = subprocess.DEVNULL
        command = [sys.executable, "-P", "-s", __file__, "serve", str(number)]
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")} | {"PYTHONHASHSEED": "0"}
        pid = subprocess.Popen(command, stdin=away, stdout=away, stderr=away, env=env,  # noqa: S603 - this very file
                               start_new_session=True).pid
        PID.write_text(str(pid), "utf-8")
    (HERE / f"go-{number}").touch()
    until, stopped = time.monotonic() + seconds, False
    while not said.is_file():
        if running() is None:
            return "ready" if said.is_file() else "memory" if killed() > before else "ended"
        if time.monotonic() > until:
            if stopped:
                os.killpg(pid, signal.SIGKILL)
                return "late"
            os.kill(pid, signal.SIGINT)
            until, stopped = time.monotonic() + GRACE_S, True
        time.sleep(POLL_S)
    return "ready"


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve(int(sys.argv[2]))
    else:
        print(state := wait(int(sys.argv[2]), float(sys.argv[3])))
        said = HERE / f"say-{sys.argv[2]}.json"
        if state == "ready" and said.stat().st_size < SHORT:
            print(said.read_text("utf-8"))
        sys.stdout.flush()
        os._exit(0)
