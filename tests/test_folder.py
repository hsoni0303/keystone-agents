"""The folder that all agents of a person share: one writer for each file, and figures that keep their source."""

import re
import shlex
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.tools import StructuredTool

from keystone.agents import Keystone
from keystone.computer import Computer, Machine
from keystone.computer.tools import printed
from keystone.core.events import Event, subscribe
from keystone.core.principal import Principal
from keystone.core.results import Result
from keystone.core.specs import Worker
from keystone.core.tooling import with_meta
from keystone.folder import Folder, FolderError
from keystone.folder.kept import kept_as
from keystone.models.scripted import ScriptedChatModel, call
from keystone.server import create_app
from keystone.server.config import ServerConfig

ANA, BEN = Principal(user_id="ana"), Principal(user_id="ben")
OWNER = ANA.hashed_id()
READ_AT = datetime(2026, 5, 4, 9, tzinfo=UTC)
FOLDER_TOOLS = ["save_data", "save_text", "change_text", "open_file", "list_files"]


def loans() -> dict[str, Any]:
    """Books lent, by branch."""
    return {"day": "2026-05-04T09:00:00+00:00", "rows": [{"branch": "North", "share": 41.5},
                                                         {"branch": "South", "share": 58.5}]}


def library(tmp_path: Path, *script: Any) -> tuple[Keystone, Folder]:
    lent = with_meta(StructuredTool.from_function(loans), units={"rows.share": "percent"}, as_of="day",
                     origin="City Library")
    agents = [Worker(name=name, description="d", report="text", tools=[lent, *FOLDER_TOOLS])
              for name in ("clerk", "writer")]
    keystone = Keystone(agents, models={"main": ScriptedChatModel(script=list(script))}, entry=["clerk", "writer"],
                        root=tmp_path)
    return keystone, Folder(keystone, {})


def seen(messages: list[Any]) -> str:
    return " ".join(str(m.content) for m in messages)


async def test_a_second_agent_cites_the_first_ones_source_and_time_in_another_chat(tmp_path: Path) -> None:
    keystone, folder = library(
        tmp_path, call("loans"), call("save_data", result="{p1.rows}", file="loans.csv"), "It is saved.",
        call("open_file", file="loans.csv"), "The North has {p1.rows[0].share}.")
    await keystone.ask("Save the loans", agent="clerk", user=ANA, thread_id="one")
    [kept] = await folder.list(ANA)
    assert (kept.by, kept.how, kept.source, kept.as_of) == ("clerk", "data", "City Library", READ_AT)
    assert folder.file(ANA, "loans.csv").read_text().splitlines()[1] == "North,41.5"

    answer = await keystone.ask("How many in the North?", agent="writer", user=ANA, thread_id="two")
    assert "41.5%" in answer.text


async def test_an_opened_file_is_the_result_it_was_made_from(tmp_path: Path) -> None:
    keystone, folder = library(tmp_path)
    held = Result(id="p1", kind="tool", value=loans(), source="loans", origin="City Library", measured_at=READ_AT,
                  units={"rows.share": "percent"})
    folder.write(OWNER, kept_as("loans.csv", b"x", how="data", by="clerk"), b"x", held)
    ctx = keystone.context(ANA, thread_id="two")
    opened: Any = keystone.builder.defined_tools["open_file"]
    await opened.coroutine(file="loans.csv", runtime=Runtime(ctx))
    [again] = [ctx.results.get(rid) for rid in ctx.results.ids()]
    assert again is not None
    assert (again.source, again.origin, again.measured_at) == ("loans", "City Library", READ_AT)
    assert again.units == held.units
    assert again.is_source


async def test_the_model_reads_who_saved_it_and_what_it_is_from(tmp_path: Path) -> None:
    told: list[str] = []

    def look(messages: list[Any]) -> str:
        told.append(seen(messages))
        return "Done."

    keystone, _ = library(tmp_path, call("loans"), call("save_data", result="p1", file="loans.csv"), "Saved.",
                          call("open_file", file="loans.csv"), look)
    await keystone.ask("Save the loans", agent="clerk", user=ANA, thread_id="one")
    await keystone.ask("Open it", agent="writer", user=ANA, thread_id="two")
    assert re.search(r"loans\.csv, saved by clerk.*from City Library, as of", told[0])


async def test_a_file_has_one_writer(tmp_path: Path) -> None:
    told: list[str] = []

    def look(messages: list[Any]) -> str:
        told.append(seen(messages))
        return "Done."

    save = call("save_data", result="{p1.rows}", file="loans.csv")
    keystone, folder = library(tmp_path, call("loans"), save, "Saved.", call("loans"), save, look)
    await keystone.ask("Save the loans", agent="clerk", user=ANA, thread_id="one")
    await keystone.ask("Save the loans", agent="writer", user=ANA, thread_id="two")
    assert "written by clerk" in told[0]
    assert "a file of your own" in told[0]
    assert [k.by for k in await folder.list(ANA)] == ["clerk"]
    assert (await folder.put(ANA, "loans.csv", b"a,b\n")).by is None  # the person may
    assert folder.result(OWNER, "loans.csv") is None


async def test_a_shared_text_is_written_by_both_but_never_unread(tmp_path: Path) -> None:
    told: list[str] = []

    def look(messages: list[Any]) -> Any:
        told.append(str(messages[-1].content))
        return call("open_file", file="plan.md")

    def write() -> Any:
        return call("save_text", file="plan.md", text="# Plan\nPaint the hall, then the stairs.")

    def again(messages: list[Any]) -> Any:
        told.append(str(messages[-1].content))
        return write()

    keystone, folder = library(tmp_path, write(), look, again, "Done.", write(), "Done.")
    await folder.put(ANA, "plan.md", b"# Plan\nPaint the hall.", shared=True, thread="u1.one")
    await keystone.ask("Add the stairs", agent="clerk", user=ANA, thread_id="one")
    assert "you haven't read it as it is now" in told[0]
    assert "# Plan" in told[1]
    [plan] = await folder.list(ANA)
    assert (plan.by, plan.shared, plan.thread, plan.from_outside) == ("clerk", True, "u1.one", True)
    assert b"stairs" in folder.read(OWNER, "plan.md")
    await folder.put(ANA, "plan.md", b"# Plan\nNo paint at all.", shared=True, thread="u1.one")
    await keystone.ask("And again", agent="clerk", user=ANA, thread_id="one")
    assert folder.read(OWNER, "plan.md") == b"# Plan\nNo paint at all."


async def test_a_passage_is_changed_and_the_rest_stays_with_its_figures(tmp_path: Path) -> None:
    told: list[str] = []
    page = "# Plan\n\n| Day | Seats |\n|---|---|\n| Monday | 2,016 |\n\nPaint the hall."

    def change(messages: list[Any], **to: str) -> Any:
        told.append(str(messages[-1].content))
        return call("change_text", file="plan.md", changes=[to])

    keystone, folder = library(
        tmp_path, call("change_text", file="plan.md", changes=[{"old": "", "new": "Unread."}]),
        call("open_file", file="plan.md"),
        lambda m: change(m, old="Paint the hall.", new="Paint the hall. There are 2,016 seats."),
        lambda m: change(m, old="Paint the hall. There", new="There will be 73 guests. There"),
        lambda m: change(m, old="a", new="b"), lambda m: change(m, old="", new="Done by Ana."),
        lambda m: told.append(str(m[-1].content)) or "Done.")
    await folder.put(ANA, "plan.md", page.encode(), shared=True, thread="one")
    await keystone.ask("Change it", agent="clerk", user=ANA, thread_id="one")
    assert "is changed" in told[1]
    assert "73 is not the person's own number" in told[2]
    assert "stands there" in told[3]
    assert "is changed" in told[4]
    assert folder.read(OWNER, "plan.md").decode() == f"{page} There are 2,016 seats.\n\nDone by Ana.\n"


async def test_a_file_is_shown_without_its_program(tmp_path: Path) -> None:
    keystone, folder = library(tmp_path)
    await folder.put(ANA, "loans.csv", b"Branch,Loans\nNorth,1204\nSouth,980\n")
    await folder.put(ANA, "a.bin", b"\0\1")
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t",
                                 headers={"x-keystone-user": "ana"}) as client:
        [table] = (await client.get("/folder/loans.csv?preview=true")).json()["tables"]
        assert (table["columns"], table["rows"], table["total"]) == (
            ["branch", "loans"], [["North", "1,204"], ["South", "980"]], 2)
        assert (await client.get("/folder/a.bin?preview=true")).status_code == 422
        assert (await client.get("/folder/loans.csv")).content.startswith(b"Branch")


async def test_a_typed_figure_gets_into_no_file(tmp_path: Path) -> None:
    told: list[str] = []

    def look(messages: list[Any]) -> str:
        told.append(seen(messages))
        return "Done."

    keystone, folder = library(tmp_path, call("save_text", file="a.md", text="There were 73 loans."),
                               call("save_data", result="{p9.rows}", file="b.csv"),
                               call("save_text", file="c.csv", text="branch"), look)
    await keystone.ask("Write it down", agent="clerk", user=ANA, thread_id="one")
    assert told[0].count("Not saved") == 3
    assert await folder.list(ANA) == []


async def test_what_came_from_a_page_is_still_from_outside(tmp_path: Path) -> None:
    keystone, folder = library(tmp_path)
    page = Result(id="w1", kind="web", value={"rows": [{"a": 1}]}, source="fetch_page")
    folder.write(OWNER, kept_as("page.csv", b"a\n1\n", how="data", by="clerk"), b"a\n1\n", page)
    folder.write(OWNER, kept_as("sum.csv", b"a\n1\n", how="program", by="clerk", from_code=True), b"a\n1\n")
    ctx = keystone.context(ANA, thread_id="t")
    opened: Any = keystone.builder.defined_tools["open_file"]
    for file in ("page.csv", "sum.csv"):
        await opened.coroutine(file=file, runtime=Runtime(ctx))
    page_again, worked_out = [ctx.results.get(rid) for rid in ctx.results.ids()]
    assert page_again is not None
    assert worked_out is not None
    assert page_again.outside
    assert not page_again.from_code
    assert worked_out.from_code
    assert not worked_out.is_source


class Runtime:
    state: dict[str, Any]

    def __init__(self, context: Any) -> None:
        self.context, self.state = context, {"messages": []}


class Local(Machine):
    """Commands run here, in a folder of the test."""

    id = "local"

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()

    def start(self) -> None:
        pass

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        command = command[3:] if command[0] == "timeout" else command  # a Mac has none
        return ["sh", "-c", f"cd {shlex.quote(str(self.folder))} && exec {shlex.join(command)}"]


async def test_what_a_program_writes_is_kept_as_its_own(tmp_path: Path) -> None:
    keystone, folder = library(tmp_path)
    keystone.computers.make = lambda key, net: Local(tmp_path / "machine")
    folder.write(OWNER, kept_as("loans.csv", b"n\n1\n", how="data", by="clerk"), b"n\n1\n")
    computer: Computer = await keystone.computers.ready(ANA, "t")

    async def run(command: str) -> tuple[list[str], list[str]]:
        await folder.laying.lay(OWNER, computer)
        done = computer.machine.execute(command)
        assert done.exit_code == 0, done.output
        return await folder.laying.fetch(OWNER, computer, by="writer")

    kept, not_kept = await run("cat files/loans.csv && mkdir files/out && cp files/loans.csv files/out/copy.csv && "
                               "echo 9 >> files/loans.csv && ln -s /etc/passwd files/link && echo x > files/a.desktop")
    assert kept == ["out/copy.csv"]
    assert any("written by clerk" in why for why in not_kept)
    copy = folder.known(OWNER)["out/copy.csv"]
    assert (copy.by, copy.how, copy.from_code) == ("writer", "program", True)
    assert folder.read(OWNER, "loans.csv") == b"n\n1\n"
    assert await run("cat files/loans.csv") == ([], [])
    assert (tmp_path / "machine/files/loans.csv").read_text() == "n\n1\n"  # the folder's own lies there again

    await computer.give("person")
    (tmp_path / "machine/files/mine.txt").write_text("mine")
    await computer.give("agent")
    assert folder.known(OWNER)["mine.txt"].by is None


@pytest.mark.parametrize("path", [
    "../a.csv", "/etc/passwd", "a/../../b", ".hidden", "a.desktop", "", "a\nb", "a/b/c/d/e/f"])
async def test_no_name_leads_out_of_the_folder(tmp_path: Path, path: str) -> None:
    with pytest.raises(FolderError):
        await library(tmp_path)[1].put(ANA, path, b"x")


async def test_a_folder_holds_only_so_much_and_strangers_have_none(tmp_path: Path) -> None:
    keystone, _ = library(tmp_path)
    keystone.services.clear()
    folder = Folder(keystone, {"max_files": 1, "max_bytes": 3})
    await folder.put(ANA, "a.txt", b"abc")
    for path, data in (("b.txt", b"a"), ("a.txt", b"abcd")):
        with pytest.raises(FolderError):
            await folder.put(ANA, path, data)
    with pytest.raises(FolderError, match="signed in"):
        await folder.put(Principal(user_id="anonymous"), "a.txt", b"a")


async def test_the_routes_know_one_person_each(tmp_path: Path) -> None:
    keystone, folder = library(tmp_path)
    keystone.own_features["map"] = lambda person: None if person.user_id == "ana" else "only for Ana"
    app = create_app(keystone, ServerConfig.model_validate({"title_model": "off"}))
    folder.write(OWNER, kept_as("x/loans.csv", b"n\n1\n", how="data", by="clerk", source="City Library"), b"n\n1\n")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://here") as http:
        ana, ben = {"x-keystone-user": "ana"}, {"x-keystone-user": "ben"}
        assert (await http.put("/folder/notes.txt", content=b"mine", headers=ana)).status_code == 201
        listed = (await http.get("/folder", headers=ana)).json()
        assert [(f["path"], f["by"], f["source"]) for f in listed["files"]] == [
            ("notes.txt", None, None), ("x/loans.csv", "clerk", "City Library")]
        assert "sha256" not in listed["files"][0]
        assert (await http.get("/folder/x/loans.csv", headers=ana)).content == b"n\n1\n"
        assert (await http.get("/folder/x/loans.csv", headers=ben)).status_code == 404
        assert (await http.put("/folder/..%2Fout.txt", content=b"a", headers=ana)).status_code == 422
        assert (await http.delete("/folder/notes.txt", headers=ana)).status_code == 204
        assert len((await http.get("/folder", headers=ana)).json()["files"]) == 1
        for who, on in ((ana, True), (ben, False)):
            told = {c["id"]: c for c in (await http.get("/capabilities", headers=who)).json()}
            assert told["map"]["on"] is on
            assert told["folder"]["on"]


@pytest.fixture
def events() -> Iterator[list[Event]]:
    heard: list[Event] = []
    stop = subscribe(heard.append)
    yield heard
    stop()


async def test_the_first_agent_of_a_run_has_its_own_name(tmp_path: Path, events: list[Event]) -> None:
    keystone, _ = library(tmp_path, call("loans"), "Done.")
    await keystone.ask("Look", agent="writer", user=ANA, thread_id="one")
    assert {e.agent for e in events if e.type in ("agent.started", "results.held")} == {"writer"}


def test_a_figure_is_printed_with_its_unit() -> None:
    values, units = printed(
        "loans: 1,204 count\nshare: 10.8 %\nfine = 3.50 EUR\ngrowth_pct: 4\nroom: 12 chairs\nleft: 3")
    assert values == {"loans": 1204, "share": 10.8, "fine": 3.5, "growth_pct": 4, "left": 3}
    assert units == {"loans": "count", "share": "percent", "fine": "money:EUR", "growth_pct": "percent"}


def test_two_names_that_a_disk_takes_for_one_are_one_too_many(tmp_path: Path) -> None:
    _, folder = library(tmp_path)
    folder.write(OWNER, kept_as("loans.csv", b"clerk", how="data", by="clerk"), b"clerk")
    with pytest.raises(FolderError, match="is 'loans"):
        folder.write(OWNER, kept_as("Loans.csv", b"writer", how="data", by="writer"), b"writer")
    assert folder.read(OWNER, "loans.csv") == b"clerk"
