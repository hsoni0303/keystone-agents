"""Did it work? A tool that acts outside may bring a `check` that reads back what it wrote (`ToolMeta.check`). What
that finds is code's word: it stands in the tool's answer, and what did not work, or can't be told, under the answer,
whatever the model says."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from keystone.core.holding import hold
from keystone.core.middleware import ToolHandler, ToolOutcome
from keystone.core.run import current
from keystone.core.tooling import meta_of
from keystone.verify.middleware import UNPROVEN

log = logging.getLogger("keystone.tools")

WITHIN_S = 15.0
PAUSES_S = (0.0, 1.0, 2.0, 4.0, 7.0)
TOLD = {
    True: "Read back by code: it worked.",
    False: "Read back by code: it did NOT take effect. Say so in the answer. Don't do it again unasked.",
    None: "Code could not tell whether it took effect. Say in the answer that this is not sure. Don't do it again "
          "unasked."}


async def worked(check: Callable[..., Awaitable[bool | None]], args: dict[str, Any], said: str) -> bool | None:
    """Look until it is there, for a while: what is written may take a moment to show. None: it can't be told."""
    found: bool | None = None
    try:
        async with asyncio.timeout(WITHIN_S):
            for pause in PAUSES_S:
                await asyncio.sleep(pause)
                found = await check(args, said)
                if found:
                    break
    except TimeoutError:
        pass
    except Exception:
        log.warning("whether a call worked could not be read back", exc_info=True)
        return None
    return found


class Proves(AgentMiddleware[Any, Any, Any]):
    """Reads back what each call of a tool with a `check` wrote."""

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        done, tool = await handler(request), request.tool
        check = meta_of(tool).check if isinstance(tool, BaseTool) else None
        if check is None or tool is None or not isinstance(done, ToolMessage) or done.status == "error":
            return done
        ctx, found = current(request.runtime), await worked(check, dict(request.tool_call["args"]), done.text)
        ctx.emit("action.checked", tool=tool.name, id=request.tool_call["id"], worked=found)
        if found is not True:
            hold(ctx, {"tool": tool.name, "worked": found}, kind=UNPROVEN, source=tool.name, args={"run": ctx.run_id})
        return done.model_copy(update={"content": f"{done.text}\n{TOLD[found]}"})
