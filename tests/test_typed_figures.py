"""Which numbers in an answer count as typed by the model, and which of them pass."""

import pytest

from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.sandbox.flow import Step, typed_numbers
from keystone.verify.claims import check_claim
from keystone.verify.numbers import typed_figures
from keystone.verify.protocols import CheckContext
from keystone.verify.schemas import Answer, Claim
from keystone.verify.verifier import verify


def accepted(text: str) -> bool:
    ctx = RunContext()
    hold(ctx, {"rows": [{"store": "North", "rev": 45210}, {"store": "South", "rev": 9042}]},
         units={"rows.rev": "money:USD"})
    return verify(Answer(summary=text), CheckContext(ctx.results, display=ctx.display),
                  {"figures": "send_back"}).accepted


@pytest.mark.parametrize("text", [
    "Revenue was 99,999.",
    "North's revenue was 99,999, above South's.",
    "The shops' 4,500 orders beat last years'.",
    "Orders: 99999", "Orders:99999", "It is 99999/yr.",
    "Revenue was $5m.", "It took 45min.", "It weighs 20kg.", "There were 300orders.",
    "There were 1950 orders.", "We sold 2010 chairs.", "Orders came to 1e6.", "Orders: _99999_.", "Orders: **99999**.",
    "9/10 customers came back.", "The service level 95 was met.",
    "Revenue grew 7x.", "A threefold rise.", "3/4 of the customers came back.", "Dozens of orders came in.",
])
def test_made_up_figures_are_refused(text: str) -> None:
    assert not accepted(text)


@pytest.mark.parametrize("text", [
    "North made {p1.rows[0].rev}.", "Revenue was $45,210.", "Revenue was $45.2k.",
    "North made {p1.rows[0].rev}, 5x South's {p1.rows[1].rev}.",
    "It opens at 10:30, all week, 24/7.", "It came 3rd.", "They use 4G.", "It is due on 3 May 2026.",
    "She chose 'Ocean 11' again.",
    "Sales in 2025 were good.", "The 2024 report says so.", "Compared with 2024 sales, it is fine.", "It is open 24/7.",
    "It is on level 3.", "The key is order_123.",
])
def test_what_is_held_or_no_figure_passes(text: str) -> None:
    assert accepted(text)


def test_an_apostrophe_opens_no_quote() -> None:
    assert [f.text for f in typed_figures("North's 40 beat South's 30")] == ["40", "30"]
    assert typed_figures("He saw 'Ocean 11' there") == []


@pytest.mark.parametrize("made", ['Decimal("0.21")', "0.21", 'float("0.21")', 'Fraction("21/100")'])
def test_a_number_made_from_text_in_code_is_typed(made: str) -> None:
    assert typed_numbers([Step(f"rate = {made}\nfinal_answer(total * rate)")], set()) == ["0.21"]


@pytest.mark.parametrize(("text", "passes"), [
    ("The 50 best stores are listed.", True), ("The margin was 50%.", False), ("The margin was $50.", False),
    ("Stores above $75 count.", True),
])
def test_how_many_rows_were_asked_for_is_no_amount(text: str, passes: bool) -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"store": "North", "rev": 45210}]}, source="stores", args={"limit": 50, "least": 75})
    assert verify(Answer(summary=text), CheckContext(ctx.results, display=ctx.display),
                  {"figures": "send_back"}).accepted is passes


def claim(held: list[dict[str, object]], **said: object) -> str | None:
    ctx = RunContext()
    hold(ctx, {"rows": held})
    return check_claim(Claim.model_validate(said), ctx.results)


def test_all_rows_means_those_without_a_figure_too() -> None:
    share = {"rows": "{p1.rows.stock}", "rows_are": "more", "figures": []}
    some, every = [{"stock": 5}, {"stock": None}, {"stock": None}], [{"stock": 5}, {"stock": 2}]
    assert "2 of the 3 rows" in (claim(some, relation="share_all", **share) or "")
    assert claim(every, relation="share_all", **share) is None


@pytest.mark.parametrize(("run", "rises"), [((1, 2, 3), True), ((1, 2, 2, 3), False), ((1, 3, 2, 4), False)])
def test_rising_is_every_step(run: tuple[int, ...], rises: bool) -> None:
    ends = ["{p1.rows[0].n}", f"{{p1.rows[{len(run) - 1}].n}}"]
    said = claim([{"n": n} for n in run], relation="rising", figures=ends)
    assert (said is None) is rises


def read_page() -> RunContext:
    ctx = RunContext()
    hold(ctx, {"url": "https://rail.example/bags", "title": "Bags", "passages": [
        {"text": "Take 2 bags up to 75 cm. Tickets start at €45."}]}, kind="web", source="fetch_page", outside=True)
    return ctx


@pytest.mark.parametrize(("verdict", "stands"), [
    ("The train is better: it takes two large bags.", True), ("The train is better, from 45 euros.", True),
    ("The train is better: it takes three large bags.", False), ("The train is better, from 54 euros.", False),
    ("The train is better: it has two bars.", False)])
def test_what_a_source_says_further_down_may_be_said_in_the_verdict(verdict: str, stands: bool) -> None:
    ctx = read_page()
    text = f"{verdict}\n\nBags and fares are as the railway says ({{w1.url}})."
    assert verify(Answer(summary=text), CheckContext(ctx.results, display=ctx.display),
                  {"figures": "send_back"}).accepted is stands
