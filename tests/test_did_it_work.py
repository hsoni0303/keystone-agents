"""A tool that acts may read back what it did: what did not work stands under the answer, whatever the model says."""

from typing import Any

import pytest
from langchain_core.tools import StructuredTool

from keystone.agents import Keystone, proving
from keystone.core.events import Event, subscribe
from keystone.core.specs import Worker
from keystone.core.tooling import with_meta
from keystone.models.scripted import ScriptedChatModel, call

SHELF: list[str] = []


def put_back(book: str) -> str:
    """Put a book back on its shelf."""
    if book != "lost":
        SHELF.append(book)
    return "ok"


async def there(args: dict[str, Any], said: str) -> bool | None:
    if args["book"] == "unknown":
        raise ConnectionError("the shelf can't be reached")
    return args["book"] in SHELF


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proving, "PAUSES_S", (0.0, 0.0))


@pytest.mark.parametrize(("book", "worked", "doubt"), [
    ("roses", True, None), ("lost", False, "put_back did not take effect"),
    ("unknown", None, "whether put_back took effect is not known")])
async def test_what_was_read_back_is_said_whatever_the_model_says(book: str, worked: bool | None, doubt: str | None
                                                                  ) -> None:
    SHELF.clear()
    told: list[Event] = []
    model = ScriptedChatModel(script=[call("put_back", book=book), "It is back on its shelf."])
    tool = with_meta(StructuredTool.from_function(put_back), kind="action", risk="write", check=there)
    keystone = Keystone([Worker(name="clerk", description="d", report="text", tools=[tool])], models={"main": model})
    stop = subscribe(told.append)
    try:
        asked = await keystone.ask("Put it back", user="ana", thread_id="t")
        assert asked.is_waiting
        done = await keystone.resume({"decisions": [{"type": "approve"}]}, thread_id="t", user="ana")
    finally:
        stop()
    assert done.doubts == ([doubt] if doubt else [])
    assert [e.data["worked"] for e in told if e.type == "action.checked"] == [worked]
    assert "Read back by code" in str(model.seen[-1]) or worked is None
