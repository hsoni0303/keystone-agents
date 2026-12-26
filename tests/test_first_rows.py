"""Lists of which only some rows are shown: on purpose, or because their source cut them."""

import json
import shutil
import subprocess
from typing import Any

import pytest

from keystone.agents.sources import place_of
from keystone.artifacts.content import TableContent
from keystone.artifacts.fonts import font_for
from keystone.artifacts.material import Material
from keystone.artifacts.page_data import Given, data_of
from keystone.artifacts.pages import App, _part, build
from keystone.artifacts.pdf import _table, styles
from keystone.artifacts.tables import Export
from keystone.core.errors import KeystoneError
from keystone.core.holding import hold
from keystone.core.references import resolve
from keystone.core.results import ListInfo
from keystone.core.run import RunContext

ROWS = [{"title": f"Book {n}", "loans": n} for n in range(20)]


def held(info: ListInfo) -> Material:
    ctx = RunContext()
    hold(ctx, {"rows": ROWS}, lists={"rows": info})
    return Material(ctx.results, title="Books", sources=["p1.rows"])


def test_the_first_twenty_that_were_asked_for_become_a_file() -> None:
    made = Export().make(None, held(ListInfo(returned=20, total=200, first="-loans")))
    assert len(made.files) == 2
    assert held(ListInfo(returned=20, total=200, first="-loans")).firsts(["p1.rows"]) == ["20 of 200 rows"]


def test_twenty_that_the_source_cut_do_not() -> None:
    with pytest.raises(KeystoneError, match="look whole"):
        Export().make(None, held(ListInfo(returned=20, total=200, truncated=True)))


def test_which_rows_a_short_table_shows_must_be_said() -> None:
    whole = held(ListInfo(returned=20))
    with pytest.raises(KeystoneError, match="which 5 of the 20 rows"):
        whole.grid("p1.rows", top=5)
    assert [r["loans"] for r in whole.grid("p1.rows", top=2, sort="-loans").rows] == [19, 18]
    assert len(held(ListInfo(returned=20, total=200, first="-loans")).grid("p1.rows", top=5).rows) == 5


def test_the_remark_below_a_table_is_a_row_of_it() -> None:
    grid = held(ListInfo(returned=20)).grid("p1.rows", top=5, sort="-loans")
    font, _ = font_for(["Book"], Material(RunContext().results).theme)
    made = _table(TableContent("Books", grid, "5 of 20 rows"), font, styles(font, "#1757ac"), 480)
    table: Any = next(f for f in made if type(f).__name__ == "Table")
    assert len(table._cellvalues) == 1 + 5 + 1


def test_a_cited_title_is_compared_with_its_own_row() -> None:
    ctx = RunContext()
    hold(ctx, {"items": [{"title": f"Headline {n}", "text_is": "x" * 90} for n in range(200)]}, kind="web",
         outside=True)
    ref = f"{ctx.results.ids()[0]}.items[150].title"
    found = resolve(ref, ctx.results)
    assert found is not None
    said = place_of(found, "").text()
    assert "Headline 150" in said
    assert "Headline 3" not in said


def test_a_page_hides_what_is_hidden_and_is_dark_at_night() -> None:
    page = build(App("Books", "<p hidden>x</p>", "", "", {"lists": {}, "figures": {}, "display": {}}, []))
    assert page.count("[hidden] { display: none !important; }") == 2
    assert "light-dark(#1757ac,color-mix(in oklab,#1757ac,white 35%))" in page


def drawn(rows: str) -> list[str]:
    """What `bars` writes for these rows, run as the page runs it, on a stand-in for the browser's document."""
    material = held(ListInfo(returned=len(ROWS), total=len(ROWS)))
    data = json.dumps(json.dumps(data_of(material, [Given("books", material.grid("p1.rows"))])))
    code = f"""
        let ready;
        const element = () => ({{children: [], style: {{}}, textContent: "",
                                appendChild(one) {{ this.children.push(one); return one; }}}});
        globalThis.addEventListener = (name, then) => {{ if (name === "DOMContentLoaded") ready = then; }};
        globalThis.NodeFilter = {{}};
        globalThis.document = {{getElementById: () => ({{textContent: {data}}}), createElement: element,
                               createTreeWalker: () => ({{nextNode: () => false}})}};
        {_part("inside.js")}
        page((data, show, sum, label, bars) => console.log(JSON.stringify(
            bars({rows}, "books.title", "books.loans").children.map((one) => one.textContent || one.style.width))));
        ready();"""
    ran = subprocess.run(["node", "-"], input=code, capture_output=True, text=True, timeout=20, check=False)
    return json.loads(ran.stdout) if ran.returncode == 0 else [ran.stderr]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_a_bar_is_drawn_for_a_row_that_calls_its_figure_something_else() -> None:
    assert drawn('[{title: "A", value: 4}, {title: "B", value: 1}]') == ["A", "100%", "4", "B", "25%", "1"]
    assert 'without "loans"' in drawn('[{title: "A", x: 4, y: 1}]')[0]
