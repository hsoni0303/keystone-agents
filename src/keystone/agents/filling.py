"""References in the arguments of a tool that acts outside the run, filled in with what they name.

A mail, a ticket or a post is read by people who hold no results, so `{p1.total}` goes out as `$4.2M`. An argument
that takes a number or a list, and is one reference, gets the held value itself."""

from __future__ import annotations

from typing import Any

from keystone.core.display import Display, figure
from keystone.core.references import REFERENCE, find_all, resolve, strings, unresolved_reason
from keystone.core.results import Results
from keystone.core.tooling import choices, definitions


def fill(value: Any, schema: dict[str, Any], results: Results, display: Display) -> Any:
    """`value` with its references filled in; `schema` is the JSON schema of the tool's arguments. A reference that
    can't be filled in stays as it is written (`unfilled` says why)."""
    return _fill(value, schema, definitions(schema), results, display)


def unfilled(value: Any, results: Results) -> list[str]:
    """What is wrong with the references still in `value`."""
    wrong = []
    for ref in dict.fromkeys(ref for text in strings(value) for ref in find_all(text)):
        found = resolve(ref, results)
        wrong.append(unresolved_reason(ref, results) if found is None else f"{{{ref}}} is a list or a group: name one "
                     "figure in it" if isinstance(found.value, list | dict) else f"{{{ref}}} was not filled in")
    return wrong


def _fill(value: Any, schema: dict[str, Any], defs: dict[str, Any], results: Results, display: Display) -> Any:
    options = choices(schema, defs)
    if isinstance(value, dict):
        fields = {name: field for option in options for name, field in option.get("properties", {}).items()}
        return {k: _fill(v, fields.get(k, {}), defs, results, display) for k, v in value.items()}
    if isinstance(value, list):
        items: dict[str, Any] = next((o["items"] for o in options if isinstance(o.get("items"), dict)), {})
        return [_fill(v, items, defs, results, display) for v in value]
    if not isinstance(value, str):
        return value
    types = {option.get("type") for option in options}
    if (whole := REFERENCE.fullmatch(value.strip())) and types - {None, "null"} and "string" not in types:
        found = resolve(whole.group(1), results)
        return value if found is None else found.value
    return REFERENCE.sub(lambda m: _shown(m.group(1), results, display) or m.group(0), value)


def _shown(ref: str, results: Results, display: Display) -> str | None:
    found = resolve(ref, results)
    if found is None or isinstance(found.value, list | dict):
        return None
    return figure(found.value, found.unit, display)
