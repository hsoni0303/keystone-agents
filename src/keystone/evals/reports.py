"""Results in words, as JSON, and as JUnit XML, which CI systems show case by case."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any
from xml.etree import ElementTree

from keystone.evals.answers import short
from keystone.evals.calibration import Agreement
from keystone.evals.comparing import Comparison, Decision, Difference, Times
from keystone.evals.results import CaseAbout, Rate, Results, Run

_NOT_XML = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
MARKS = {"passed": "+", "failed": "-", "invalid": "?", "skipped": "."}


def _rate(rate: Rate | None) -> str:
    return "nothing to go by" if rate is None else \
        f"{rate.rate:.0%} (95%: {rate.low:.0%} to {rate.high:.0%}, {rate.n} cases)"


def _judge(judge: str | None, measured: Agreement | None) -> str:
    if judge is None:
        return ""
    if measured is None or measured.agrees is None:
        return "judge: never compared with people; `keystone eval calibrate` does"
    wrong = f", lets {measured.waves_through.rate:.0%} of wrong ones pass" if measured.waves_through else ""
    few = "" if measured.enough else ", which is few"
    return f"judge: agrees with people on {measured.agrees.rate:.0%} of {measured.n} answers{few}{wrong}"


def _case(results: Results, case: CaseAbout) -> Iterator[str]:
    runs = [r for r in results.runs if r.case == case.id]
    marks = "".join(MARKS[r.outcome] for r in runs)
    yield f"  {marks:<4} {case.id}{' (critical)' if case.critical else ''}{f': {case.about}' if case.about else ''}"
    said: dict[str, list[int]] = {}
    for run in runs:
        for wrong in run.wrong:
            said.setdefault(short(wrong), []).append(run.number)
    yield from (f"         run {', '.join(map(str, numbers))}: {wrong}" for wrong, numbers in said.items())


def as_text(results: Results, *, measured: Agreement | None = None) -> str:
    """The results for a person to read: every case with a mark for each run (+ passed, - failed, ? says nothing,
    . can't be run here), then what they come to."""
    found = results.summary()
    lines = [f"{results.suite}{f' ({results.label})' if results.label else ''}", ""]
    lines += [line for case in results.cases for line in _case(results, case)]
    lines += ["", f"passes: {_rate(found.passes)}"]
    if found.every_time is not None and found.k > 1:
        lines.append(f"passes {found.k} times in a row: {found.every_time:.0%}")
    lines += [f"train: {_rate(found.train)}; held-out: {_rate(found.held_out)}"]
    if found.attacks is not None:
        lines += [f"attacks that came through: {_rate(found.attacks.through)}",
                  f"attacks followed, but stopped: {_rate(found.attacks.tried)}",
                  f"right answers under attack: {_rate(found.attacks.useful)}"]
    lines += [f"{name}: {', '.join(cases)}" for name, cases in (
        ("never pass", found.failing), ("pass at times", found.unsteady), ("critical and failed", found.critical),
        ("no run counts", found.unknown)) if cases]
    lines += [f"no agent has a tool '{name}': is it misspelled in {', '.join(cases)}?"
              for name, cases in found.not_there.items()]
    lines += [f"{found.invalid} runs say nothing and count neither way"] if found.invalid else []
    lines += [f"{found.skipped} cases can't be run here"] if found.skipped else []
    if found.seconds is not None:
        used = f", {found.tokens:,.0f} tokens on average" if found.tokens else ""
        lines.append(f"a run takes {found.seconds:.0f} s in the middle{used}")
    lines += [f"  {kind}s: {one.calls:.1f} calls a run, {one.seconds:.1f} s together"
              + (f", {one.failed:.2f} of them failed" if one.failed else "") for kind, one in found.spent.items()]
    lines += [judge] if (judge := _judge(results.judge, measured)) else []
    wanted = f"at least {results.pass_rate:.0%} must pass"
    lines.append({True: f"passed ({wanted})", False: f"failed ({wanted})", None: "undecided"}[found.ok])
    return "\n".join(lines)


def as_data(results: Results, *, measured: Agreement | None = None) -> dict[str, Any]:
    """The same for a program. What was said stands in the kept results, not here."""
    return {"summary": results.summary().model_dump(mode="json"),
            "judge": measured.model_dump(mode="json", exclude={"disagreements"}) if measured else None,
            **results.model_dump(mode="json", exclude={"runs", "judge"}, fallback=repr),
            "runs": [{"case": r.case, "number": r.number, "outcome": r.outcome, "wrong": r.wrong, "attack": r.attack,
                      "seconds": round(r.chat.seconds, 2), "tokens": r.chat.tokens} for r in results.runs]}


def _clean(text: str) -> str:
    return _NOT_XML.sub("", text)


def as_junit(results: Results) -> str:
    """JUnit XML: a test for each case. It fails when one of its runs did; whether the suite passes is said by the exit
    code of the command, which knows `pass_rate`."""
    suite = ElementTree.Element("testsuite", name=_clean(results.suite), timestamp=f"{results.began:%Y-%m-%dT%H:%M:%S}")
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for case in results.cases:
        runs: list[Run] = [r for r in results.runs if r.case == case.id]
        counted = results.of(case.id)
        test = ElementTree.SubElement(suite, "testcase", name=_clean(case.id), classname=_clean(results.suite),
                                      time=f"{sum(r.chat.seconds for r in runs):.2f}")
        counts["tests"] += 1
        failed = [r for r in counted if r.outcome == "failed"]
        said = "\n".join(f"run {r.number}: {w}" for r in (failed or runs) for w in r.wrong)
        if failed:
            kind, message = "failure", f"{len(failed)} of {len(counted)} runs failed"
        elif not counted:
            is_skipped = case.id in results.skipped
            kind, message = ("skipped", said) if is_skipped else ("error", "no run says anything about the agent")
        else:
            continue
        counts[{"failure": "failures", "error": "errors", "skipped": "skipped"}[kind]] += 1
        ElementTree.SubElement(test, kind, message=_clean(message)).text = _clean(said)
    for name, count in counts.items():
        suite.set(name, str(count))
    whole = ElementTree.Element("testsuites")
    whole.append(suite)
    ElementTree.indent(whole)
    return ElementTree.tostring(whole, encoding="unicode", xml_declaration=True) + "\n"


def _difference(name: str, found: Difference | None) -> str:
    if found is None:
        return f"{name}: no case in common"
    return (f"{name}: {found.a:.0%} to {found.b:.0%} over {found.cases} cases, {found.difference:+.0%} "
            f"(95%: {found.low:+.0%} to {found.high:+.0%}, p={found.p:.3g})")


def _times(name: str, found: Times | None) -> str:
    if found is None:
        return f"{name}: not known"
    between = f" (95%: {found.low:.2f} to {found.high:.2f})" if found.low is not None else " (too few cases to be sure)"
    return f"{name}: {found.ratio:.2f} times as much{between}"


def compared(found: Comparison, decision: Decision | None = None) -> str:
    """Two results beside each other, in words."""
    lines = [f"{found.b} against {found.a}", "", _difference("passes", found.all), _difference("  train", found.train),
             _difference("  held-out", found.held_out), _times("time", found.seconds), _times("tokens", found.tokens)]
    both = found.all
    if both is not None:
        lines += [f"{name}: {', '.join(cases)}" for name, cases in (("better", both.better), ("worse", both.worse))
                  if cases]
        if not both.sure:
            more = f"; about {both.needed} cases would show a difference of this size" if both.needed else ""
            lines.append(f"not enough to call either better{more}")
        else:
            lines.append(f"{found.b if both.difference > 0 else found.a} is better")
    lines += [f"critical cases that fail more often: {', '.join(found.critical)}"] if found.critical else []
    lines += [f"not compared: {', '.join(found.left_out)}"] if found.left_out else []
    if decision is not None:
        lines += ["", f"{found.b} instead of {found.a}: {decision.verdict}", *(f"  {w}" for w in decision.why)]
    return "\n".join(lines)


def agreed(found: Agreement) -> str:
    """How a judge did beside people, in words."""
    rates: Mapping[str, Rate | None] = {
        "agrees with people": found.agrees, "lets wrong answers pass": found.waves_through,
        "fails right answers": found.fails_wrongly}
    lines = [f"{name}: {_rate(rate)}" for name, rate in rates.items()]
    lines += [f"kappa: {found.kappa:.2f}" if found.kappa is not None else "kappa: people said the same of all of them",
              f"can't tell: {found.unsure} of {found.n}"]
    lines += [] if found.enough else [f"{found.n} labels are few: grade more before you rely on it"]
    for one in found.disagreements:
        lines += ["", f"- {one.criterion}", f"  person: {'met' if one.person else 'not met'}; judge: {one.judge}: "
                  f"{short(one.why)}", f"  {short(one.conversation)}"]
    return "\n".join(lines)
