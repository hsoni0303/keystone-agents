"""What is read from files and pages, and what is drawn and written."""

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import docx
import pytest
from docx.oxml import parse_xml
from pptx import Presentation
from python_calamine import CalamineWorkbook

from keystone.agents.making import artifact_problems, writer_for
from keystone.artifacts.charts import ChartSpec, plan
from keystone.artifacts.config import ArtifactsConfig, Theme
from keystone.artifacts.diagrams.spec import DiagramSpec
from keystone.artifacts.diagrams.spec import plan as plan_diagram
from keystone.artifacts.drawing import draw
from keystone.artifacts.fonts import font_for
from keystone.artifacts.kinds import ArtifactError
from keystone.artifacts.material import Material
from keystone.artifacts.slides import Deck, SlidesSpec, slides_asked
from keystone.artifacts.tables import Export, Workbook, WorkbookSpec
from keystone.core.holding import hold
from keystone.core.pack import Labels
from keystone.core.run import RunContext
from keystone.documents.config import ReadLimits
from keystone.documents.readers import UNSURE, read_csv, read_word
from keystone.tools.pages import page_tables

WORD = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def test_word_text_in_tracked_changes_and_controls_is_read(tmp_path: Path) -> None:
    file = docx.Document()
    p = file.add_paragraph("Staff get ")
    p._p.append(parse_xml(f'<w:ins {WORD} w:id="1" w:author="a"><w:r><w:t>25</w:t></w:r></w:ins>'))
    p._p.append(parse_xml(f'<w:del {WORD} w:id="2" w:author="a"><w:r><w:delText>20</w:delText></w:r></w:del>'))
    p.add_run(" days of leave.")
    file.element.body.insert(1, parse_xml(
        f"<w:sdt {WORD}><w:sdtPr/><w:sdtContent><w:p><w:r><w:t>Signed by the board.</w:t></w:r></w:p></w:sdtContent>"
        "</w:sdt>"))
    file.element.body.insert(1, parse_xml(
        f"<w:sdt {WORD}><w:sdtPr><w:showingPlcHdr/></w:sdtPr><w:sdtContent><w:p><w:r><w:t>Click here.</w:t></w:r></w:p>"
        "</w:sdtContent></w:sdt>"))
    file.save(str(tmp_path / "a.docx"))
    found = read_word(tmp_path / "a.docx", ReadLimits())
    text = "\n".join(p.text for p in found.passages)
    assert "Staff get 25 days of leave." in text
    assert "Signed by the board." in text
    assert "Click here" not in text
    assert any("tracked" in note for note in found.notes)


@pytest.mark.parametrize(("lines", "column", "unsure"), [
    (["1.234;12,50", "2.500;3,00"], [1234, 2500], False),
    (["1.234,50;a", "2.500,00;b"], [1234.5, 2500.0], False),
    (["1.234;a", "2.500;b"], ["1.234", "2.500"], True),
    (["1.234;0.5", "2.500;1.25"], [1.234, 2.5], False),
    (["100;a", "250;b"], [100, 250], False),
])
def test_a_dot_for_thousands_in_a_csv(tmp_path: Path, lines: list[str], column: list[Any], unsure: bool) -> None:
    (tmp_path / "a.csv").write_text("\n".join(["sold;other", *lines, ""]))
    found = read_csv(tmp_path / "a.csv", ReadLimits())
    assert [row["sold"] for row in found.tables[0].rows] == column
    assert (UNSURE in found.notes) is unsure


def test_a_web_table_with_spanning_cells() -> None:
    page = b"""<table><tr><th rowspan="2">Region</th><th rowspan="2">City</th><th colspan="2">2025</th></tr>
      <tr><th>Sales</th><th>Staff</th></tr>
      <tr><td rowspan="2">North</td><td>Oslo</td><td>10</td><td rowspan="2">4</td></tr>
      <tr><td>Bergen</td><td>20</td></tr><tr><td>South</td><td>Rome</td><td>5</td><td>6</td></tr></table>"""
    table = page_tables(page, "http://x").tables[0]
    assert table.rows == [{"region": "North", "city": "Oslo", "c_2025_sales": 10, "c_2025_staff": 4},
                          {"region": "North", "city": "Bergen", "c_2025_sales": 20, "c_2025_staff": None},
                          {"region": "South", "city": "Rome", "c_2025_sales": 5, "c_2025_staff": 6}]


def material(value: dict[str, Any], title: str = "", sources: tuple[str, ...] = ()) -> Material:
    ctx = RunContext()
    hold(ctx, value)
    return Material(ctx.results, title=title, sources=[*sources])


def chart(rows: list[dict[str, Any]], **spec: Any) -> Any:
    held = material({"rows": rows})
    return plan(ChartSpec.model_validate({"title": "Loans", "source": "{p1.rows}", **spec}), held)


def test_a_line_runs_through_time_whatever_it_is_sorted_by() -> None:
    rows = [{"month": f"2026-0{m}", "loans": n} for m, n in ((1, 5), (2, 9), (3, 7), (4, 8))]
    made = chart(rows, form="line", category="month", values=["loans"], sort="-loans")
    assert made.series[0].values == [5, 9, 7, 8]
    with pytest.raises(ArtifactError, match="follows"):
        chart([{"step": f"Step {n}", "loans": n} for n in (3, 1, 2)], form="line", category="step", values=["loans"],
              sort="-loans")


def test_other_is_made_of_the_smallest_parts() -> None:
    sold = {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 900, "g": 4000, "h": 800}
    made = chart([{"name": k, "sold": v} for k, v in sold.items()], form="share", category="name", values=["sold"],
                 sort="name")
    assert [s.name for s in made.series] == ["d", "e", "f", "g", "h", "Other"]
    assert made.series[-1].values == [6]


def test_lists_exported_together_are_files_of_their_own() -> None:
    held = material({"first": [{"a": 1}], "second": [{"a": 2}]}, title="All the loans of every branch and region "
                    "in the whole country for the last year", sources=("p1.first", "p1.second"))
    names = [file.name for file in Export().make(None, held).files]
    assert len(set(names)) == len(names) == 3


def test_text_without_spaces_is_broken_into_lines() -> None:
    text = "图书馆去年的借阅量比前一年增长了很多，尤其是儿童图书。" * 3
    font, _ = font_for([text], Theme())
    lines = font.lines(text, 12, 200, 99)
    assert "".join(lines) == text
    assert len(lines) >= len(text) * 12 // 200
    assert all(font.width(line, 12) <= 200 for line in lines)
    assert font.lines("a few words here", 12, 1000, 9) == ["a few words here"]


def test_many_caveats_take_several_slides() -> None:
    held = material({"rows": [{"a": 1}]})
    said = ["一" * 180 for _ in range(30)]
    font, _ = font_for(said, held.theme)
    deck = Deck(SimpleNamespace(title="T", caveats=said, sources=[], font=font), held)  # type: ignore[arg-type]
    deck.about()
    slides = Presentation(io.BytesIO(deck.finish())).slides
    assert len(slides) > 1
    assert sum(len(shape.text_frame.paragraphs) for slide in slides for shape in slide.shapes
               if "一" in shape.text_frame.text) == 30


@pytest.mark.parametrize(("above", "remarks"), [
    ([None, "Amara", "Kofi"], 1), ([None, "Amara", "Amara"], 0), (["North", "North", "South"], 0)])
def test_a_superior_who_is_not_in_the_list_is_named(above: list[str | None], remarks: int) -> None:
    rows = [{"name": name, "under": up} for name, up in zip(("Amara", "Lena", "Omar"), above, strict=True)]
    spec = DiagramSpec.model_validate({"form": "tree", "title": "Staff", "rows": {
        "source": "{p1.rows}", "start": "under", "end": "name"}})
    assert len(plan_diagram(spec, material({"rows": rows})).remarks) == remarks


def test_gains_and_losses_have_their_sign_and_colour() -> None:
    held = material({"rows": [{"branch": "Harbour", "change": 4}, {"branch": "Hill", "change": -3}]})
    held.labels = Labels.model_validate({"columns": {"change": {"signed": True}}})
    made = plan(ChartSpec.model_validate({"form": "bars", "title": "Change", "source": "{p1.rows}",
                                          "category": "branch", "values": ["change"]}), held)
    font, _ = font_for(["Change"], held.theme)
    shapes = draw(made, held.theme, font, held.number).contents
    assert {"+4", "-3"} <= {getattr(s, "text", None) for s in shapes}
    colours = {str(color.hexval()) for s in shapes if (color := getattr(s, "fillColor", None)) is not None}
    assert {f"0x{color[1:]}" for color in (held.theme.gain, held.theme.loss)} <= colours


@pytest.mark.parametrize(("title", "refused"), [
    ("Harbour and Hill", True), ("Harbour leads", False), ("Branches without Hill", False)])
def test_a_title_names_only_what_is_drawn(title: str, refused: bool) -> None:
    rows = [{"branch": b, "loans": n} for b, n in (("Harbour", 9), ("Old Town", 7), ("Hill", 2))]
    spec = ChartSpec.model_validate({"form": "bars", "title": title, "source": "{p1.rows}", "category": "branch",
                                     "values": ["loans"], "top": 2})
    assert bool([why for _, why in spec.problems(material({"rows": rows})) if "names Hill" in why]) is refused


@pytest.mark.parametrize(("text", "number"), [
    ("Make five slides on the loans.", 5), ("a 4-slide deck for the board", 4), ("6 short slides, please", 6),
    ("up to five slides", None), ("3-5 slides", None), ("Put the 12 branches on slides", None),
    ("one slide for each branch", None), ("Change slide 3: two slides are too full, make eight slides", None)])
def test_how_many_slides_are_asked_for(text: str, number: int | None) -> None:
    assert slides_asked(text) == number


def test_slides_are_as_many_as_asked_for_and_their_charts_can_be_read() -> None:
    held = material({"rows": [{"branch": f"Branch {chr(65 + n)}", "loans": n + 1} for n in range(24)]})
    held.asked = "Make five slides."
    chart = {"form": "bars", "title": "Loans", "source": "{p1.rows}", "category": "branch", "values": ["loans"]}
    spec = SlidesSpec.model_validate({"title": "Loans", "slides": [{"title": "All of them", "chart": chart},
                                                                 {"title": "The first", "chart": chart | {"top": 9}}]})
    found = dict(spec.problems(held))
    assert found.keys() == {"slides", "slides[0].chart"}
    assert "write 5" in found["slides"]
    assert "too small to read" in found["slides[0].chart"]


def test_a_workbook_explains_the_columns_that_need_it() -> None:
    ctx = RunContext()
    hold(ctx, {"rows": [{"branch": "Hill", "turnover": 3.5}]}, meanings={"rows.turnover": "loans for each book held"})
    held = Material(ctx.results, labels=Labels.model_validate({"columns": {"turnover": {"explain": True}}}))
    spec = {"title": "Branches", "sheets": [{"name": "Branches", "source": "{p1.rows}"}]}
    made = Workbook().make(WorkbookSpec.model_validate(spec), held)
    first = CalamineWorkbook.from_filelike(io.BytesIO(made.files[0].data)).get_sheet_by_index(0).to_python()
    assert ["Turnover", "loans for each book held"] in first
    assert not list(WorkbookSpec.model_validate(spec | {"notes": ["A line."] * 6}).problems(held))
    full = WorkbookSpec.model_validate(spec | {"notes": ["A line."] * 7})
    assert "at a glance" in dict(full.problems(held))["figures"]


def test_writers_of_files_get_the_house_style_and_your_checks() -> None:
    config = ArtifactsConfig(guide="Write plainly.", checks={"house_style": "send_back"})
    writer = writer_for(Workbook(), config, None)
    assert str(writer.prompt).endswith("Write plainly.")
    assert writer.report.checks["house_style"] == writer.report.checks["artifact"] == "send_back"
    assert "house_style" in artifact_problems({}, config)[-1].message


def test_a_line_runs_over_names_that_have_an_order() -> None:
    rows = [{"on": day, "loans": n} for n, day in enumerate(("Mon", "Tue", "Wed"), 1)]
    assert chart(rows, form="line", category="on", values=["loans"]).form == "line"
    with pytest.raises(ArtifactError):
        chart([{"on": name, "loans": 1} for name in ("Mon", "North")], form="line", category="on", values=["loans"])
