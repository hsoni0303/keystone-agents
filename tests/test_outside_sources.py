"""What pages, lists and people write, as an answer takes it over."""

from datetime import UTC, datetime
from typing import Any

import pytest

from keystone.core.addresses import GivenAddresses, safe_text
from keystone.core.errors import KeystoneError
from keystone.core.holding import captured, hold
from keystone.core.render import render
from keystone.core.run import RunContext
from keystone.documents.showing import Source, hold_text
from keystone.documents.tabular import as_rows
from keystone.tools import ToolMeta, tool
from keystone.tools.pages import page_tables, page_text
from keystone.tools.rows import Aggregate, Where, table
from keystone.verify.numbers import typed_figures, written_numbers

MOTTO = "<h1>Reading opens every door</h1><p>" + "The library is open on Sundays from ten to four. " * 8 + "</p>"


@pytest.mark.parametrize(("head", "title"), [
    ("", None), ("<title>Opening hours</title>", "Opening hours"),
    ("<meta property='og:title' content='Hours'><title>Hours - Library</title>", "Hours")])
def test_a_page_has_its_own_title_or_none(head: str, title: str | None) -> None:
    body = f"<html><head>{head}</head><body><article>{MOTTO}</article></body></html>".encode()
    page = page_text(body, "https://library.example/hours")
    assert (page.title, page_tables(body, page.url).title) == (title, title)
    source = Source("web", "fetch_page", "page", "url", {}, 5000)
    shown, _ = hold_text(RunContext(), source, {"url": page.url, "title": page.title}, page.held(), page.lines())
    assert f"title: {title or '(none)'}" in shown


def page_opened(source: str) -> GivenAddresses:
    ctx = RunContext()
    hold(ctx, {"url": "https://library.example/hours", "text": MOTTO}, kind="web", source=source,
         args={"url": "https://library.example/hours"})
    return GivenAddresses(ctx)


def test_a_page_that_stands_open_can_be_cited_by_its_address() -> None:
    given = page_opened("browser_open")
    assert "https://library.example/hours" in given
    assert "https://library.example/hours?said=secret" not in given
    assert "https://library.example/hours" not in page_opened("echo")


@pytest.fixture
def loans() -> Any:
    ctx = RunContext()
    held = hold(ctx, {"rows": [{"branch": "Harbour", "late_days": 3, "loans": 70},
                               {"branch": "Hill", "late_days": 5, "loans": 30}]})
    return lambda: table(f"{{{held.id}.rows}}", ctx.results)


def test_a_total_is_not_named_after_one_of_its_rows(loans: Any) -> None:
    for name in ("harbour", "Harbour_loans", "most at the hill"):
        with pytest.raises(KeystoneError, match="own figure"):
            loans().totals([Aggregate(fn="max", column="loans", name=name)])
    for name in ("most_loans", "all_branches", None):
        assert list(loans().totals([Aggregate(fn="max", column="loans", name=name)])[0].values()) == [70]
    harbour = loans()
    harbour.where([Where(column="branch", value="Harbour")], RunContext().results)
    assert harbour.totals([Aggregate(fn="max", column="loans", name="harbour")])[0] == {"harbour": 70}


@pytest.mark.parametrize(("passage", "link"), [
    ({"text": "Two pounds a day."}, "https://library.example/fees"),
    ({"text": "Two pounds a day.", "page": 4}, "https://library.example/fees#page=4")])
def test_a_passage_as_the_target_of_a_link_is_its_address(passage: dict[str, Any], link: str) -> None:
    ctx = RunContext()
    held = hold(ctx, {"url": "https://library.example/fees", "passages": [passage]}, kind="web",
                fresh_at=datetime.now(UTC))
    text = render(f"See [the fees]({{{held.id}.passages[0].text}}).", ctx.results).text
    assert text == f"See [the fees]({link})."
    assert safe_text(text, GivenAddresses(ctx)) == (text, [])


@pytest.mark.parametrize(("text", "value", "kind"), [
    ("It cost Rs 8 lakh crore.", 8e12, "money"), ("It cost Rs.500 then.", 500, "money"),
    ("It cost Rs. 1,200 then.", 1200, "money"), ("It cost 500 Rs then.", 500, "money"),
    ("It rose by 612 pts.", 612, "percent"), ("It sold 5 thousand crore.", 5e10, "scaled")])
def test_amounts_as_people_write_them(text: str, value: float, kind: str) -> None:
    assert [(f.value, f.kind) for f in typed_figures(text)] == [(value, kind)]
    assert value in written_numbers(text)


def test_the_end_of_a_columns_name_says_its_unit() -> None:
    _, units = as_rows(["day", "rain_mm", "wind_kmh", "price_min", "price_eur", "share_pct", "note_cm"],
                       [["Saturday", 14, 46, 3, 4.5, 12, "wide"], ["Sunday", 0, 12, 2, 4, 9, "low"]], 10)
    assert units == {"rain_mm": "quantity:mm", "wind_kmh": "quantity:km/h", "price_eur": "money:EUR",
                     "share_pct": "percent"}


async def test_a_letter_is_named_as_a_reader_knows_it() -> None:
    @tool
    def read_letter(stall: str) -> str:
        """The letter of a stall."""
        return "We need 11 kW."

    @tool(meta=ToolMeta(origin="Letter"))
    def fetch(stall: str) -> str:
        """The letter of a stall."""
        return "We need 11 kW."

    named = []
    for one in (read_letter, fetch):
        ctx = RunContext()
        message = await one.ainvoke({"args": {"stall": "Churro"}, "id": "1", "name": one.name, "type": "tool_call"})
        captured(ctx, one, {"stall": "Churro"}, message)
        named.append(ctx.results.get("x1").value["from"])
    assert named == ["Read letter: Churro", "Letter: Churro"]
