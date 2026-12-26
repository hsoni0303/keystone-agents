"""Sentences about a whole list are counted by code."""

import pytest

from keystone.core.holding import hold
from keystone.core.results import ListInfo
from keystone.core.run import RunContext
from keystone.verify.protocols import CheckContext
from keystone.verify.schemas import Answer, Claim, TableRef
from keystone.verify.verifier import verify

MOVED = {"Harbour": -12.1, "Hill": -10.4, "Castle": -11.0, "Mill": 3.2, "Lake 7": 4.0}


def said(summary: str, *, whole: bool = True, claims: list[Claim] | None = None) -> list[str]:
    ctx = RunContext()
    rows = [{"branch": b, "loans": n * 100, "change": c} for n, (b, c) in enumerate(MOVED.items(), 1)]
    hold(ctx, {"rows": rows}, units={"change": "percent", "loans": "count"}, source="branches",
         lists=None if whole else {"rows": ListInfo(returned=5, truncated=True)})
    checks = CheckContext(results=ctx.results, said=frozenset({10.0}))
    answer = Answer(summary=f"{summary} See {{p1.rows[0].change}}.", claims=claims or [])
    found = verify(answer, checks, {"figures": "send_back", "counts": "send_back", "claims": "send_back"})
    return [i.message for i in found.refused]


@pytest.mark.parametrize("wrong", [
    "Harbour and Hill are the only two down more than 10%.",
    "{p1.rows[0].branch} ({p1.rows[0].change}) and Hill are the only branches down more than 10%.",
    "None of the branches is up.", "All five branches are down.", "Two of the five fell by more than 10%.",
    "Most branches are up.", "Harbour is down and the rest are up.", "No branch has more than 400 loans.",
    "Every branch is within 10% of flat."])
def test_a_wrong_count_goes_back_with_the_right_one(wrong: str) -> None:
    [why] = said(wrong)
    assert "of the 5 rows" in why or "of the 4 rows" in why
    assert "{p1.rows[" in why


def test_it_names_the_one_that_was_forgotten() -> None:
    [why] = said("Harbour and Hill are the only two down more than 10%.")
    assert "3 of the 5 rows" in why
    assert "Castle ({p1.rows[2].change})" in why


@pytest.mark.parametrize("right", [
    "Harbour, Hill and Castle are the only three down more than 10%.", "Three of the five are down more than 10%.",
    "Only two branches are up.", "Mill and Lake 7 are up; the rest are down.", "Most branches are down."])
def test_a_right_count_may_be_typed(right: str) -> None:
    assert said(right) == []


@pytest.mark.parametrize("unclear", [
    "All branches in the north are up.", "In the north, all branches are up.", "All branches but Harbour are up.",
    "Nearly all branches are up.", "Are all branches up?", "All branches that opened late are up.",
    "Harbour is only up a little.", "None of the paperbacks is up.", "All branches are up on the week before."])
def test_what_is_not_understood_whole_is_left_alone(unclear: str) -> None:
    assert said(unclear) == []


def test_nothing_is_counted_over_a_list_that_was_cut() -> None:
    assert said("None of the branches is up.", whole=False) == []


def test_a_claim_can_state_a_count() -> None:
    def claim(number: str) -> Claim:
        return Claim(relation="count", figures=[number], rows="{p1.rows.change}", rows_are="less", than="-10")
    assert said("See the table.", claims=[claim("3")]) == []
    assert "3 of the 5 rows" in said("See the table.", claims=[claim("2")])[0]


@pytest.mark.parametrize(("summary", "whole", "right"), [
    ("One of the twelve stalls has no insurance: Wool & Wave.", True, True),
    ("One of the nine stalls has no insurance: Wool & Wave.", True, False),
    ("One of the twelve stalls has no insurance: Wool & Wave.", False, False)])
def test_the_length_of_the_list_in_its_table_may_be_said_in_words(summary: str, whole: bool, right: bool) -> None:
    ctx = RunContext()
    stalls = ["Wool & Wave", *(f"Stall {c}" for c in "ABCDEFGHIJK")]
    hold(ctx, {"rows": [{"stall": s, "insured": s != "Wool & Wave"} for s in stalls]}, source="letters",
         lists=None if whole else {"rows": ListInfo(returned=12, truncated=True)})
    answer = Answer(summary=summary, tables=[TableRef(ref="{p1.rows}")])
    found = verify(answer, CheckContext(results=ctx.results), {"figures": "send_back"})
    assert (not found.refused) == right
