"""What was written on an earlier day, for an agent to read now: held as that day's words, so that a figure in it can
only be given with where and when it is from (G16)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from keystone.core.clock import own_zone
from keystone.core.display import figure
from keystone.core.holding import fence_outside, hold
from keystone.core.run import RunContext


def written_then(ctx: RunContext, what: str, at: datetime, text: dict[str, Any], *, source: str,
                 args: dict[str, Any] | None = None) -> tuple[str, str]:
    """One piece (`what`: chat, note) as the agent reads it, and the id it is held under."""
    at = at.astimezone(own_zone(ctx))
    day = figure(at.date().isoformat(), "date", ctx.display)
    value = {"from": f"your {what} of {day}", **text}
    result = hold(ctx, value, kind="earlier", source=source, args=args, fresh_at=at, lists={},
                  caveats=[f"Figures from the {what} of {day} are as they were that day."])
    return fence_outside(f"{result.id}: {json.dumps(value, ensure_ascii=False)}", result), result.id


def as_then(what: str, shown: Sequence[tuple[str, str]]) -> tuple[str, dict[str, Any]]:
    """Those pieces as a tool's answer, with how to cite them."""
    head = (f"{what} What was true then may not be now: for today's figure read the data again. To give a number from "
            "one, write it exactly as it stands there with where it is from in brackets in the same sentence: "
            f"12 ({{{shown[0][1]}.from}}).")
    return "\n\n".join([head, *(text for text, _ in shown)]), {"result_ids": [id_ for _, id_ in shown]}
