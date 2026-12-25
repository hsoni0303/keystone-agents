"""Which numbers in an answer count as typed by the model, and which of them pass."""

import pytest

from keystone.core.holding import hold
from keystone.core.run import RunContext
from keystone.sandbox.flow import Step, typed_numbers
from keystone.verify.numbers import typed_figures
from keystone.verify.protocols import CheckContext
from keystone.verify.schemas import Answer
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
    "Revenue grew 7x.", "A threefold rise.", "3/4 of the customers came back.", "Dozens of orders came in.",
])
def test_made_up_figures_are_refused(text: str) -> None:
    assert not accepted(text)


@pytest.mark.parametrize("text", [
    "North made {p1.rows[0].rev}.", "Revenue was $45,210.", "Revenue was $45.2k.",
    "North made {p1.rows[0].rev}, 5x South's {p1.rows[1].rev}.",
    "It opens at 10:30, all week, 24/7.", "It came 3rd.", "They use 4G.", "It is due on 3 May 2026.",
    "She chose 'Ocean 11' again.",
])
def test_what_is_held_or_no_figure_passes(text: str) -> None:
    assert accepted(text)


def test_an_apostrophe_opens_no_quote() -> None:
    assert [f.text for f in typed_figures("North's 40 beat South's 30")] == ["40", "30"]
    assert typed_figures("He saw 'Ocean 11' there") == []


@pytest.mark.parametrize("made", ['Decimal("0.21")', "0.21", 'float("0.21")', 'Fraction("21/100")'])
def test_a_number_made_from_text_in_code_is_typed(made: str) -> None:
    assert typed_numbers([Step(f"rate = {made}\nfinal_answer(total * rate)")], set()) == ["0.21"]
