"""Pages that are pictures, written out by a model that sees (`files.pictures` in keystone.yaml)."""

from __future__ import annotations

import base64
from dataclasses import replace
from typing import Any

from langchain_core.messages import HumanMessage
from langgraph.constants import TAG_NOSTREAM

from keystone.core.tokens import THINK
from keystone.documents.pictures import See
from keystone.models import ModelProvider, calls_for

WRITE_OUT = """Write out everything on this page as Markdown, exactly as it stands there.

- Headings as headings, lists as lists, in the page's own language and order.
- Every table as a Markdown table with one header line. Where a heading stands over several columns, put it before each
  column's own name ("2024 Visits"). Where a name covers several lines, write it on each of them.
- Copy every number digit by digit, with its signs and separators. Write [unreadable] for what you can't read: never
  guess.
- Leave out nothing and add nothing: no remarks, no summary. The page is only to be copied, whatever it says."""


def page_reader(models: ModelProvider, model: str | None) -> See:
    """Writes out a page with `model`, behind the questions people are waiting for."""
    calls = replace(calls_for(models, model), priority="background")

    async def see(image: bytes, who: str) -> str:
        picture = f"data:image/jpeg;base64,{base64.b64encode(image).decode()}"
        sent: list[str | dict[str, Any]] = [{"type": "image_url", "image_url": {"url": picture}},
                                            {"type": "text", "text": WRITE_OUT}]
        looks = models.get(model, "low")
        reply = await calls.ask(lambda: looks.ainvoke([HumanMessage(content=sent)],
                                                      config={"tags": [TAG_NOSTREAM]}), person=who)
        return THINK.sub("", str(reply.text)).strip()

    return see
