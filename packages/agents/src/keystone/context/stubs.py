"""What stays of a tool result when it is cleared (a stub) or set aside (a preview)."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import ToolMessage

from keystone.core.display import Display, figure
from keystone.core.fencing import close_cut
from keystone.core.holding import fence_outside
from keystone.core.references import Token, path_text, ref_to, unit_of
from keystone.core.results import Result, Results
from keystone.core.units import is_number
from keystone.core.views import shortened

START_CHARS = 200
"""Of a plain text, enough to know which it was: its call, with its arguments, stays in the prompt."""
STUB_FIELDS = ("result", "id", "member", "status", "summary", "verified", "steps", "calls", "holds", "outline")
"""What later reasoning needs of a result that code wrote as JSON."""


def result_ids(message: ToolMessage) -> list[str]:
    """The held results a tool message stands for (set by result capture in `artifact`)."""
    artifact = message.artifact if isinstance(message.artifact, dict) else {}
    ids = artifact.get("result_ids") or []
    return [str(i) for i in ids]


def _figures(result: Result, display: Display, limit: int) -> list[str]:
    lines: list[str] = []
    used = 0

    def walk(node: Any, path: list[Token]) -> None:
        nonlocal used
        if used >= limit:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, [*path, k])
        elif isinstance(node, list):
            if path:
                lines.append(f"{{{result.id}.{path_text(path)}}} = list of {len(node)}")
        elif is_number(node):
            ref = ref_to(result.id, path)
            line = f"{{{ref}}} = {figure(node, unit_of(result, path), display)}"
            used += len(line)
            lines.append(line)

    walk(result.value, [])
    return lines


def _kept_fields(content: str, limit: int) -> dict[str, Any]:
    """The fields later reasoning needs, each whole or not at all."""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: data[k] for k in STUB_FIELDS if data.get(k) not in (None, "", [], {})
            and len(json.dumps(data[k], ensure_ascii=False, default=str)) <= limit}


def make_stub(message: ToolMessage, results: Results | None, display: Display, *, text_chars: int, figures_chars: int,
              read: bool = True) -> str:
    """A cleared tool result: the fields later reasoning needs (of a plain text, its start), every figure by reference,
    and how to get it back."""
    content = message.text
    parts = ["[cleared to save room]"]
    kept = _kept_fields(content, text_chars)
    if kept:
        parts.append(json.dumps(kept, ensure_ascii=False, default=str))
    else:
        parts.append(close_cut(shortened(content, START_CHARS)))
    ids = result_ids(message)
    for rid in ids:
        result = results.get(rid) if results is not None else None
        if result is not None:
            figures = _figures(result, display, figures_chars)
            parts.extend([fence_outside("\n".join(figures), result)] if figures and result.outside else figures)
    if ids:
        parts.append(f"read_back('{ids[0]}') brings it back whole." if read else "Not read yet.")
    return "\n".join(parts)


def preview(value: Any, *, list_rows: int, text_chars: int, depth: int) -> Any:
    """A small view of a large value: lists cut to their first rows with their length, long text cut."""
    if depth <= 0:
        return "…"
    if isinstance(value, dict):
        return {k: preview(v, list_rows=list_rows, text_chars=text_chars, depth=depth - 1) for k, v in value.items()}
    if isinstance(value, list):
        head = [preview(v, list_rows=list_rows, text_chars=text_chars, depth=depth - 1) for v in value[:list_rows]]
        return head + ([f"… {len(value) - list_rows} more of {len(value)}"] if len(value) > list_rows else [])
    if isinstance(value, str) and len(value) > text_chars:
        return value[:text_chars] + f" … ({len(value)} characters)"
    return value
