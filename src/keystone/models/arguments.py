"""Arguments that came as JSON text. A tool-call parser reads each value by the type the tool declares; where a schema
allows more than one (`list[str] | None`), some keep the text, so a list the model wrote rightly arrives as
'["a", "b"]' and is refused. Such a value is read as what the schema says it is, at any depth; nothing is guessed."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterable
from typing import Any

from langchain_core.tools import BaseTool

from keystone.core.tooling import choices, definitions, parameters_of

Schema = dict[str, Any]
FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")
_JSON = {"array": list, "object": dict}
_LIKE_JSON = re.compile(r"\s*(?:\[|\{\s*[\"'}])")
"""A text that means to be JSON; one that opens with a reference ("{p1.total} rose") doesn't."""
_STRAY = re.compile(r"[\s.,;}\]]{0,3}")


def _closed(text: str) -> str:
    """`text` with the brackets it left open closed: models leave out the last one of a long list. One that ends inside
    a quoted text was cut off and stays as it is."""
    still_open: list[str] = []
    quoted = escaped = False
    for char in text:
        if quoted:
            quoted, escaped = escaped or char != '"', not escaped and char == "\\"
        elif char == '"':
            quoted = True
        elif char in "[{":
            still_open.append("]" if char == "[" else "}")
        elif char in "]}" and (not still_open or still_open.pop() != char):
            return text
    return text if quoted else text + "".join(reversed(still_open))


def _whole(text: str) -> Any:
    """The value `text` opens with, when nothing but a stray mark or two follows it."""
    value, end = json.JSONDecoder().raw_decode(text)
    if not _STRAY.fullmatch(text, end):
        raise json.JSONDecodeError("more follows the value", text, end)
    return value


def repair_json(text: str) -> Any:
    """Parse almost-JSON; raises ValueError when it can't be read."""
    cleaned = FENCE.sub("", text.strip())
    mended = re.sub(r",\s*([}\]])", r"\1", _closed(cleaned))
    for attempt in (cleaned, mended):
        try:
            return _whole(attempt)
        except json.JSONDecodeError:
            pass
    try:
        # Python writes more than JSON holds: a tuple becomes a list, a set or bytes is no JSON at all
        return json.loads(json.dumps(ast.literal_eval(mended)))
    except (ValueError, SyntaxError, TypeError) as exc:
        raise ValueError(f"not JSON: {text[:80]}") from exc


def _types(option: Schema) -> set[str]:
    kind = option.get("type")
    if isinstance(kind, list):
        return set(kind)
    return {kind} if kind else {"object"} if "properties" in option else set()


def _from_text(text: str, options: list[Schema], defs: Schema) -> Any:
    """The list or object a text was meant to be; plain words where a list of texts belongs are its one item."""
    allowed = {t for option in options for t in _types(option)}
    if "string" in allowed or not allowed & _JSON.keys():
        return text
    if _LIKE_JSON.match(text):
        try:
            parsed = repair_json(text)
        except ValueError:
            return text
        return parsed if isinstance(parsed, tuple(_JSON[t] for t in allowed & _JSON.keys())) else text
    texts = any("string" in _types(item) for option in options if option.get("items")
                for item in choices(option["items"], defs))
    return [text] if texts and text.strip() else text


def _read(value: Any, schema: Schema, defs: Schema) -> Any:
    options = choices(schema, defs)
    if isinstance(value, str):
        value = _from_text(value, options, defs)
    elif isinstance(value, dict) and set(value) == {"text"} and [_types(o) for o in options] == [{"string"}]:
        return value["text"]
    if isinstance(value, list):
        items = next((o["items"] for o in options if o.get("items")), None)
        return [_read(item, items, defs) for item in value] if items else value
    if isinstance(value, dict):
        fields: Schema = next((o["properties"] for o in options if o.get("properties")), {})
        return {k: _read(v, fields[k], defs) if k in fields else v for k, v in value.items()}
    return value


def decode(args: dict[str, Any], parameters: Schema) -> dict[str, Any]:
    """`args` with every list or object that came as text read as what `parameters` declare."""
    defs = definitions(parameters)
    fields = parameters.get("properties") or {}
    return {name: _read(value, fields[name], defs) if name in fields else value for name, value in args.items()}


def schemas(tools: Iterable[Any]) -> dict[str, Schema]:
    """The parameters of each tool a model was offered."""
    out: dict[str, Schema] = {}
    for tool in tools:
        if isinstance(tool, BaseTool):
            out[tool.name] = parameters_of(tool)
        elif isinstance(tool, dict):
            function = tool.get("function") or tool
            if function.get("name"):
                out[str(function["name"])] = function.get("parameters") or {}
    return out
