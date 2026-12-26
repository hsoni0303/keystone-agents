"""Mail, calendars and the MCP server made from an API's contract, against APIs that are not there."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from typing import Any

import httpx
import pytest

from keystone.connectors.messages import people_in, read_message, write_message
from keystone.connectors.microsoft import Microsoft
from keystone.connectors.planning import _slot
from keystone.connectors.protocols import Access, File, MailQuery
from keystone.core.connectors import Answered, ConnectorError, MailContent
from keystone.core.run import RunContext
from keystone.mcp.server.arguments import check, input_schema
from keystone.mcp.server.calls import Caller, Calls
from keystone.mcp.server.catalog import build_catalog
from keystone.mcp.server.config import ServiceConfig
from keystone.mcp.server.upstream import Upstream
from keystone.voice.calls.meaning import is_echo

ACCESS = Access(token="x")


def test_a_name_with_raw_letters_can_be_sent_on() -> None:
    mail = read_message("From: J\u00fcrgen <j@x.de>\r\nSubject: Gr\u00fc\u00dfe\r\n\r\nhello".encode(), "1")
    assert (mail.sender.name, mail.sender.address, mail.subject) == ("J\u00fcrgen", "j@x.de", "Gr\u00fc\u00dfe")
    assert people_in("J\u00fcrgen <j@x.de>")[0].name == "J\u00fcrgen"
    odd = read_message(b"From: J\xfcrgen <j@x.de>\r\n\r\nhello", "1")
    assert odd.sender.name.encode() == "J\ufffdrgen".encode()


def test_a_mail_the_library_cant_read_is_text() -> None:
    raw = b"From: a@b.c\r\nSubject: Offer\r\nContent-Type: text/plain; charset*0*=;*1=\r\n\r\nTwenty chairs."
    for kind in (b"text/plain; utf-8*", b"text/plain; charset*0*=;*1=", b"text/plain; a*x=1", b"text/plain; *="):
        mail = read_message(raw.replace(b"text/plain; charset*0*=;*1=", kind), "1")
        assert (mail.subject, mail.body) == ("Offer", "Twenty chairs.")


def test_an_answer_names_a_long_id_as_it_is() -> None:
    long, first = f"<{'a' * 120}@mail.example.com>", "<first@example.com>"
    mail = MailContent(to=("a@b.c",), subject="Re: x", body="Yes.",
                       answers=Answered(id="1", message_id=long, references=(first,)))
    raw = write_message("me@example.com", mail, [])
    sent = message_from_bytes(raw)
    assert sent["In-Reply-To"] == long
    assert sent["References"].split() == [first, long]
    assert b"=?" not in raw


def outlook(answer: Callable[[httpx.Request], httpx.Response]) -> Microsoft:
    return Microsoft("id", transport=httpx.MockTransport(answer))


async def test_an_unread_mail_is_found_behind_many_read_ones() -> None:
    def head(id: str, read: bool) -> dict[str, Any]:
        return {"id": id, "subject": "invoice", "isRead": read, "receivedDateTime": "2026-05-01T10:00:00Z",
                "from": {"emailAddress": {"address": "a@b.c", "name": "A"}}}

    def answer(request: httpx.Request) -> httpx.Response:
        if "skiptoken" in str(request.url):
            return httpx.Response(200, json={"value": [head("late", False)]})
        return httpx.Response(200, json={"value": [head(str(i), True) for i in range(50)],
                                         "@odata.nextLink": f"{request.url.copy_with(query=None)}?$skiptoken=2"})

    found = await outlook(answer).search(ACCESS, MailQuery(words="invoice", unread=True))
    assert [h.id for h in found] == ["late"]


def _pdf(size: int) -> File:
    return File(name="a.pdf", media_type="application/pdf", data=b"0" * size)


async def test_a_mail_too_large_for_microsoft_is_not_tried() -> None:
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(len(request.content))
        return httpx.Response(202)

    mail = MailContent(to=("a@b.c",), subject="x", body="y")
    app = outlook(answer)
    with pytest.raises(ConnectorError, match="size"):
        await app.send(ACCESS, "me@x.de", mail, [_pdf(2_900_000)])
    await app.send(ACCESS, "me@x.de", mail, [_pdf(2_000_000)])
    assert len(asked) == 1


def test_an_event_can_be_made_longer_or_moved() -> None:
    start = datetime(2030, 5, 3, 14, tzinfo=UTC)
    ctx, before = RunContext(), (start, start + timedelta(minutes=30))
    assert _slot(ctx, None, None, None, 60, before) == (start, start + timedelta(minutes=60))
    assert _slot(ctx, None, None, None, None, before) == before
    moved = _slot(ctx, None, "2030-05-04", "15:00", None, (start, start + timedelta(minutes=90)))
    assert moved is not None
    assert moved[1] - moved[0] == timedelta(minutes=90)


CONTRACT: dict[str, Any] = {
    "openapi": "3.1.0", "paths": {
        "/orders": {"get": {"parameters": [
            {"name": "status", "in": "query", "schema": {"type": "array", "items": {"$ref": "#/components/schemas/S"}}},
            {"name": "year", "in": "query", "schema": {"anyOf": [{"type": "integer"}, {"type": "null"}]}},
            {"name": "limit", "in": "query", "schema": {"type": "integer", "maximum": 100}}]}},
        "/orders/{id}/lines": {"get": {"parameters": [{"name": "id", "in": "path", "schema": {"type": "string"}}]}}},
    "components": {"schemas": {"S": {"type": "string", "enum": ["open", "closed"]},
                               "Tree": {"type": "object", "items": {"$ref": "#/components/schemas/Tree"}}}}}


def served(answer: Callable[[httpx.Request], httpx.Response], rows: int = 100) -> Calls:
    config = ServiceConfig.model_validate({"service": "shop", "base_url": "http://shop.example", "openapi": "x",
                                           "paging": {"max": rows}})
    catalog = build_catalog(config, CONTRACT)
    return Calls(config, catalog, Upstream(config, catalog, httpx.MockTransport(answer)))


def test_a_tool_is_listed_with_whole_types() -> None:
    calls = served(lambda _: httpx.Response(200, json=[]))
    op = calls.catalog.tool("orders")
    assert op is not None
    schema = input_schema(op, calls.config)
    assert "$ref" not in json.dumps(schema)
    assert schema["properties"]["status"]["items"] == {"type": "string", "enum": ["open", "closed"]}
    assert schema["properties"]["year"]["type"] == "integer"
    assert "Not valid" in str(check(calls.models["orders"], {"status": ["lost"]}))
    assert "Not valid" in str(check(calls.models["orders"], {"year": "soon"}))


async def test_an_argument_does_not_leave_its_address() -> None:
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json=[])

    calls = served(answer)
    op = calls.catalog.tool("orders_lines")
    assert op is not None
    for odd in ("..", ".", ""):
        assert (await calls.call(op, {"id": odd}, Caller())).refusal
    assert asked == []
    assert (await calls.call(op, {"id": "a..b"}, Caller())).refusal is None


@pytest.mark.parametrize(("there", "cut"), [(100, True), (99, False)])
async def test_a_page_as_long_as_the_source_allows(there: int, cut: bool) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        limit = int(request.url.params["limit"])
        rows = [{"n": i} for i in range(min(there, limit))]
        return httpx.Response(422) if limit > 100 else httpx.Response(200, json=rows)

    calls = served(answer)
    op = calls.catalog.tool("orders")
    assert op is not None
    found = await calls.call(op, {"limit": 100}, Caller())
    assert found.refusal is None
    assert found.view is not None
    assert found.view["lists"]["rows"]["truncated"] is cut


@pytest.mark.parametrize(("heard", "said", "echo"), [
    ("wait one moment please I meant March not May", "One moment.", False),
    ("what about yesterday then", "Yes.", False),
    ("the sales in March were twenty", "The sales in March were twenty thousand euros.", True),
    ("one moment", "One moment.", True),
    ("the sales in march where twenty thousand euro", "The sales in March were twenty thousand euros.", True),
])
def test_what_is_an_echo(heard: str, said: str, echo: bool) -> None:
    assert is_echo(heard, said) is echo
