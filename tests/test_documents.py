"""Files read into tables, in the process that reads them."""

from pathlib import Path

import pytest

from keystone.documents.building import make_table
from keystone.documents.config import ReadLimits
from keystone.documents.worker import read_file


async def test_a_file_is_read_in_a_process_of_its_own(tmp_path: Path) -> None:
    file = tmp_path / "loans.csv"
    file.write_text("branch,loans\nharbour,100\nmill,200\n")
    found = await read_file(file, "csv")
    assert found.tables[0].rows == [{"branch": "harbour", "loans": 100}, {"branch": "mill", "loans": 200}]


@pytest.mark.parametrize(("lines", "columns", "count"), [
    ([["Branch", "Loans"], ["harbour", 100], ["mill", 200], ["lake", 400, "estimated"], ["hill", 50]],
     ["branch", "loans", "column_3"], 4),
    ([["Branch", "Loans"], ["lake", 400, "estimated"], ["hill", 50], ["mill", 200]],
     ["branch", "loans", "column_3"], 3),
    ([["Region", 2024, 2025], ["N", 1, 2], ["S", 3, 4, "est"], ["W", 5, 6]],
     ["region", "c_2024", "c_2025", "column_4"], 3),
    ([["Printed on", "3 May"], ["Branch", "Loans", "Staff"], ["lake", 4, 2], ["hill", 5, 3]],
     ["branch", "loans", "staff"], 2),
])
def test_a_row_with_a_remark_is_no_header(lines: list[list[object]], columns: list[str], count: int) -> None:
    table = make_table(lines, ReadLimits())
    assert table is not None
    assert (list(table.rows[0]), len(table.rows)) == (columns, count)
