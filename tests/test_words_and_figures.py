"""Figures put in by code fit the words around them, and what stays wrong can be left out."""

from datetime import UTC, datetime
from typing import Any

import pytest

from keystone.agents import Keystone
from keystone.core.display import DEFAULT_DISPLAY
from keystone.core.holding import hold, list_infos
from keystone.core.render import render
from keystone.core.run import RunContext
from keystone.core.specparts import ReportSettings
from keystone.core.specs import Worker
from keystone.core.tooling import ToolMeta
from keystone.models.scripted import ScriptedChatModel, call
from keystone.tools import tool
from keystone.verify.figures import sourced
from keystone.verify.protocols import CheckContext, Issue, check
from keystone.verify.render import data_as_of
from keystone.verify.schemas import Answer, Claim, TableRef
from keystone.verify.verifier import verify

UNITS = {"change": "percent", "share": "percent", "fines": "money:USD", "wait": "days", "from_high": "percent",
         "left": "money:EUR"}
ROW = {"branch": "Harbour", "change": -1.2, "share": 12.0, "fines": -30.0, "wait": 20, "from_high": -4.0,
       "left": -320.0, "day": "2026-12-24", "fits": False, "late": -76}


def held() -> RunContext:
    ctx = RunContext()
    hold(ctx, ROW | {"hill": -3.4}, units={**UNITS, "hill": "percent"})
    return ctx


@pytest.mark.parametrize(("written", "reads"), [
    ("down {p1.change}", "down 1.2%"), ("fell by {p1.change} at Harbour and {p1.hill} at Hill",
                                       "fell by 1.2% at Harbour and 3.4% at Hill"),
    ("Harbour fell by {p1.change} (from 3.4 to 2.2) and Hill by {p1.hill}",
     "Harbour fell by 1.2% (from 3.4 to 2.2) and Hill by 3.4%"),
    ("Harbour fell by {p1.change} and Hill changed by {p1.hill}", "Harbour fell by 1.2% and Hill changed by -3.4%"),
    ("a loss of {p1.fines}", "a loss of $30"), ("a change of {p1.change}", "a change of -1.2%"),
    ("fell from {p1.change} to {p1.hill}", "fell from -1.2% to -3.4%"),
    ("down {p1.change}, and the hill is at {p1.hill}", "down 1.2%, and the hill is at -3.4%"),
    ("{p1.from_high} from its yearly high", "4% below its yearly high"),
    ("{p1.left} over what was planned", "€320 over what was planned"), ("goes {p1.left} beyond that line",
                                                                       "goes €320 beyond that line"),
    ("already {p1.left} over.", "already €320 over."), ("over the plan by {p1.left}", "over the plan by €320"),
    ("{p1.left} is left", "-€320 is left"), ("{p1.left} over the week", "-€320 over the week"),
    ("{p1.change} above the limit", "-1.2% above the limit"),
    ("about {p1.change} below the average", "about 1.2% below the average"),
    ("The trip is {p1.late} days off", "The trip is 76 days off"), ("{p1.late} days", "-76 days"),
    ("{p1.change} cheaper than before", "1.2% cheaper than before"),
    ("{p1.share}% of them", "12% of them"), ("{p1.wait} days", "20 days"), ("${p1.fines}", "-$30"),
    ("Harbour {p1.branch} is open", "Harbour is open"), ("Harbour ({p1.branch})", "Harbour"),
    ("the 24 December count ({p1.day})", "the 24 December count"),
    ("Too few seats ({p1.fits}).", "Too few seats."), ("Fits: {p1.fits}", "Fits: no"),
    ("the 23 December count ({p1.day})", "the 23 December count (2026-12-24)")])
def test_a_figure_fits_its_words(written: str, reads: str) -> None:
    assert render(written, held().results).text == reads


def refused(text: str, ctx: RunContext, **given: Any) -> list[str]:
    checks = CheckContext(results=ctx.results, **given)
    return [i.message for i in verify(Answer(summary=text), checks, dict.fromkeys(("references", "figures"), "log")
                                      ).logged]


def test_nothing_rises_by_a_figure_below_zero() -> None:
    assert "below zero" in refused("Loans rose {p1.change}.", held())[0]


def test_an_address_is_no_number() -> None:
    ctx = RunContext()
    hold(ctx, {"results": [{"url": "https://library.example/fees", "title": "Fees"}]}, kind="web", outside=True)
    ref = f"{{{ctx.results.ids()[0]}.results[0].url}}"
    assert "is an address" in refused(f"Fees are up {ref}%.", ctx)[0]
    assert refused(f"Fees are up ({ref}).", ctx) == []


def test_a_number_the_person_gave_stays_theirs() -> None:
    ctx = RunContext()
    hold(ctx, {"visits": 2500.4}, units={"visits": "count"})
    found = verify(Answer(summary="No branch had above 2,500."), CheckContext(ctx.results, said=frozenset({2500.0})),
                   {"figures": "send_back"})
    assert found.obj == Answer(summary="No branch had above 2,500.")


def test_the_time_of_figures_is_theirs() -> None:
    ctx = RunContext()
    hold(ctx, {"period": {"end": "2026-12-23"}, "loans": 40}, as_of="period.end")
    assert data_as_of(Answer(summary="{p1.loans}"), ctx.results, DEFAULT_DISPLAY) == "23 Dec 2026"
    hold(ctx, {"at": "2026-12-23T18:30:00Z", "loans": 40}, as_of="at")
    assert ctx.results.all()[1].measured_at == datetime(2026, 12, 23, 18, 30, tzinfo=UTC)


def test_the_first_rows_of_a_ranked_list_are_no_cut() -> None:
    info = list_infos({"rows": [{"loans": 9}], "total": 40, "ranked_by": "-loans"})["rows"]
    assert (info.first, info.total) == ("-loans", 40)


async def test_what_is_refused_to_the_end_is_left_out() -> None:
    wrong = "Harbour lent 77 books. That is a lot. Hill is open {p1.wait}."
    model = ScriptedChatModel(script=[call("waiting"), wrong, wrong, wrong])

    @tool(meta=ToolMeta(units={"wait": "days"}))
    def waiting() -> dict[str, int]:
        """How long people wait."""
        return {"wait": 20}

    ends = ReportSettings(schema="text", refused="leave_out")
    desk = Worker(name="desk", description="d", tools=[waiting], report=ends)
    reply = await Keystone([desk], models={"main": model}).ask("How long?")
    assert "77" not in reply.text
    assert "a lot" not in reply.text
    assert "Hill is open 20 days." in reply.text
    assert "1 statement" not in reply.text
    assert "2 statements are left out" in reply.text
    assert reply.doubts == []
    assert reply.flags[0].startswith("figures: left out")


async def test_a_check_of_your_own_sees_what_was_asked_and_done() -> None:
    seen: list[CheckContext] = []

    @check("sees", replace=True)
    def sees(obj: Any, ctx: CheckContext) -> list[Issue]:
        seen.append(ctx)
        return []

    def shelve(book: str) -> str:
        """Put a book back."""
        return "done"

    model = ScriptedChatModel(script=[call("shelve", book="Emma"), "It is on the shelf."])
    desk = Worker(name="desk", description="d", tools=[shelve],
                  report=ReportSettings(schema="text", checks=["sees"]))
    await Keystone([desk], models={"main": model}).ask("Is Emma back?")
    assert (seen[0].asked, seen[0].alone, seen[0].done) == ("Is Emma back?", False, frozenset({"shelve"}))


@pytest.mark.parametrize(("than", "said", "fine"), [
    ("Friday", 2, True), ("Friday", 3, False), ("no", 1, True), ("no", 2, False), ("less 1", 1, True),
    ("less 1", 2, False), ("more 0", 2, True), ("less 0", 1, False)])
def test_a_count_of_rows_that_say_a_word_needs_no_more(than: str, said: int, fine: bool) -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"day": "Friday", "insured": True}, {"day": "Friday", "insured": False},
                        {"day": "Sunday", "insured": True}]})
    column = "day" if than == "Friday" else "insured"
    rows_are, _, than = than.rpartition(" ")
    answer = Answer(summary="So it is.", claims=[Claim.model_validate({
        "relation": "count", "figures": [str(said)], "says": "so it is", "rows": f"{{p1.rows.{column}}}",
        "than": than, "rows_are": rows_are or None})])
    assert (not verify(answer, CheckContext(results=ctx.results), {"claims": "send_back"}).refused) is fine


@pytest.mark.parametrize(("text", "fine"), [
    ("Three stalls are insured, two have no insurance.", True),
    ("Two stalls are insured, three have no insurance.", False),
    ("Two of the stalls on the quay are insured.", True),
    ("Four stalls are uninsured.", False),
    ("Two stalls give no power.", True),
    ("Three of them (Ash, Birch and Cedar) pay later.", True),
    ("Four of them (Ash, Birch and Cedar) pay later.", False),
    ('Two pay later: Ash ("on Friday") and Birch.', True)])
def test_a_count_of_rows_in_words_is_counted_by_code(text: str, fine: bool) -> None:
    ctx = RunContext()
    rows = [("quay", True, 3.5), ("quay", True, 9.5), ("quay", False, None), ("hill", True, None), ("hill", False, 8.5)]
    names = ["Ash", "Birch", "Cedar", "Dale", "Elm"]
    hold(ctx, {"rows": [{"stall": n, "place": p, "insured": i, "power": w}
                        for n, (p, i, w) in zip(names, rows, strict=True)]})
    answer = Answer(summary=text, tables=[TableRef(ref="{p1.rows}")])
    assert (not verify(answer, CheckContext(results=ctx.results), {"figures": "send_back"}).refused) is fine


def test_a_page_is_cited_by_its_address_however_it_is_named() -> None:
    ctx = RunContext()
    page = hold(ctx, {"url": "https://example.com/a", "title": "A", "text": "It is open."}, outside=True).id
    said = f"It is open ({{{page}}}). Read (https://example.com/a) or https://example.com/a/b."
    assert sourced(said, ctx.results) == (
        f"It is open ({{{page}.url}}). Read ({{{page}.url}}) or https://example.com/a/b.")


def test_a_count_of_yes_and_no_is_told_what_to_write() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"insured": True}, {"insured": False}, {"insured": True}]})
    answer = Answer(summary="So it is.", claims=[Claim(relation="count", figures=["1"], says="so it is",
                                                       rows="{p1.rows.insured}", rows_are="less")])
    [found] = verify(answer, CheckContext(results=ctx.results), {"claims": "send_back"}).refused
    assert "insured is yes in 2 rows and no in 1: write `rows_are`: same" in found.message


@pytest.mark.parametrize(("written", "reads"), [
    ("Buy it early ({e1.rows[0].says}).", "Buy it early (https://town.example/tickets)."),
    ("{e1.rows[0].says}", "Tickets sell out. https://town.example/tickets"),
    ("Buy it early ({w1.passages[0]}).", "Buy it early (https://town.example/tickets).")])
def test_a_finding_that_is_cited_names_its_own_source(written: str, reads: str) -> None:
    ctx = RunContext()
    hold(ctx, {"url": "https://town.example/tickets", "passages": [{"text": "They sell out in May.", "n": 1}]},
         kind="web", source="fetch_page", outside=True)
    found = hold(ctx, {"rows": [{"says": "Tickets sell out. {w1.passages[0]}", "read": True}]}, source="research")
    done = render(written.replace("e1", found.id), ctx.results)
    assert (done.text, done.unresolved) == (reads, [])


def test_two_passages_of_one_page_name_it_once() -> None:
    ctx = RunContext()
    page = {"url": "https://town.example/fees", "passages": [{"text": "EUR 5.", "n": 1}, {"text": "Or 3.", "n": 2}]}
    held = hold(ctx, page, kind="web", source="fetch_page", outside=True).id
    done = render(f"It costs EUR 5 ({{{held}.passages[0]}}, {{{held}.passages[1]}}).", ctx.results)
    assert done.text == "It costs EUR 5 (https://town.example/fees)."


@pytest.mark.parametrize(("written", "wrong"), [
    ("The Mill House holds {p1.rows[0].rooms} rooms", True),
    ("The Mill House holds {p1.rows[1].rooms} rooms", False),
    ("The guest house holds {p1.rows[0].rooms} rooms", False),
    ("The house by the oak holds {p1.rows[0].rooms} rooms", False)])
def test_a_word_of_one_name_does_not_say_another(written: str, wrong: bool) -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"name": "Old Oak", "kind": "guest house", "rooms": 7},
                        {"name": "The Mill House", "kind": "hostel", "rooms": 9}]}, units={"rows.rooms": "count"})
    verdict = verify(Answer(summary=written), CheckContext(results=ctx.results), {"names": "send_back"})
    assert bool(verdict.refused) is wrong
