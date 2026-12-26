"""A question that was asked aloud. Its answer is heard, so it has to come soon and start with what matters: it opens
with a few sentences that can be read aloud and has little after them, tools that take long can be left out, and the
models can think less. It is worked on and checked like any other."""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware import AgentState, ModelRequest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.tools import BaseTool

from keystone.core.middleware import RequestMiddleware, ToolHandler, ToolOutcome, not_run
from keystone.core.run import RunContext, current
from keystone.core.state import IN_PARTS, SPOKEN
from keystone.voice.config import SpokenAnswers

INTERRUPTED = "interrupted"
"""The same, for how much of the last answer they had heard when they spoke (empty: nothing of it)."""
HEARD = """This question was asked aloud. A machine wrote it down, so a name may be misspelt: take the known name that \
sounds like it. The start of your answer is read aloud. Open with at most {most} short sentences that give the answer \
itself and can be followed by ear: the main finding, few figures, no list, table, link or heading. After them \
comes only what the question still needs, to be read on the screen. Somebody waits in silence while you work: look up \
what the question itself asks for and answer from that, without working out more that nobody asked about. Answer in \
the language of the question."""
CUT_SHORT = "They spoke while your last answer was read to them, so do not take for granted that they know it. {far}"
SO_FAR = 'They had heard it as far as: "{heard}"'
HEARD_NOTHING = "They had heard nothing of it."
SO_FAR_CHARS = 300


def asked_aloud(props: Any) -> dict[str, Any]:
    """What a request says of a question that was spoken (`forwardedProps.spoken`, `.interrupted` and `.in_parts`), as
    services of its run."""
    props = props if isinstance(props, dict) else {}
    aloud, heard = props.get(SPOKEN) is True, props.get(INTERRUPTED)
    return {SPOKEN: aloud, INTERRUPTED: heard if aloud and isinstance(heard, str) else None,
            IN_PARTS: aloud and props.get(IN_PARTS) is True}


def heard_note(answers: SpokenAnswers) -> Any:
    """What stands after such a question (a context provider)."""
    def note(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        if not ctx.service(SPOKEN) or ctx.frame.depth > 0:
            return None
        said, heard = HEARD.format(most=answers.sentences), ctx.service(INTERRUPTED)
        if heard is None:
            return said
        far = SO_FAR.format(heard=heard[-SO_FAR_CHARS:]) if heard else HEARD_NOTHING
        return f"{said}\n\n{CUT_SHORT.format(far=far)}"

    return note


class Quicker(RequestMiddleware[AgentState[Any]]):
    """Works on a spoken question without the tools named, and with less thinking where that is asked for."""

    def __init__(self, answers: SpokenAnswers, model: Any) -> None:
        """`model`: the agent's model, set for the effort of a spoken question; None: as it is."""
        super().__init__()
        self.off, self.model = frozenset(answers.tools_off), model

    def prepared(self, request: ModelRequest) -> ModelRequest:
        if not current(request.runtime).service(SPOKEN):
            return request
        changed: dict[str, Any] = {"model": self.model} if self.model is not None else {}
        if self.off:
            changed["tools"] = [t for t in request.tools if (
                t.name if isinstance(t, BaseTool) else str(t.get("name") or "")) not in self.off]
        return request.override(**changed)

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolOutcome:
        name = request.tool_call["name"]
        if name not in self.off or not current(request.runtime).service(SPOKEN):
            return await handler(request)
        return not_run(request, f"Not done: {name} is not used for a question asked aloud. Answer without it, and say "
                                "that it can be asked for in writing.")
