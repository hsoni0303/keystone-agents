"""The board: every piece of a team's work, who has it, what it waits for and how it stands. It is the plan with the
calls made beside it and the pieces that members suggest, read from what the run holds anyway.

Clients get it whole whenever it moves (`board.changed`), and a member that begins gets a line for each other piece. A
member may suggest a further piece (`suggest_step`); it stands beside its report, and only the lead puts it to work."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.agents.ledger import Suggestion, ledger
from keystone.agents.notes import checked, tells_why_not
from keystone.agents.teamwork import Call, rules_of, teamwork
from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence
from keystone.core.run import RunContext, current
from keystone.core.sources import outside_sources
from keystone.core.specs import OrchestratorSpec
from keystone.core.strict import Strict
from keystone.core.tooling import Runtime, own_tool
from keystone.core.views import shortened
from keystone.verify.render import qualify_data

REASON_CHECKS = ("references", "addresses")
"""What the reason for a suggestion must pass. Its figures are left alone: only the lead reads it, whose own answer may
say no figure that isn't held, while the need becomes a request that another member builds on."""
SHOWN_CHARS = 200
SHOWN = 20
"""What a member that begins reads of the board: so much of each piece, and so many pieces."""


def pieces(lead: RunContext) -> list[dict[str, Any]]:
    """The pieces of this lead's work: the steps of its plan, its other calls, and what members suggest."""
    book, calls = ledger(lead), teamwork(lead).under(lead)
    found = []
    for step in book.plan.steps if book.plan else []:
        name = book.calls.get(step.id)
        call = calls.pop(name, None) if name else None
        waits = [d for d in step.depends_on if book.status.get(d) != "done"]
        status = _stands(call) if call else book.stands(step)
        found.append({"id": step.id, "member": step.member, "need": step.need, "status": status, "call": name,
                      "waits_for": waits if call is None else []})
    replaced = {name for name in calls if name in book.dropped}
    found += [{"id": name, "member": call.member, "need": call.asked[-1], "status": _stands(call), "call": name,
               "waits_for": []} for name, call in calls.items() if call.lead is not None and name not in replaced]
    return found + [{"id": s.id, "member": s.member, "need": s.need, "status": "suggested", "call": None,
                     "waits_for": [], "by": s.by, "why": s.why} for s in book.suggested if not s.taken]


def _stands(call: Call) -> str:
    return "queued" if call.status == "running" and not call.working else call.status


def moved(parent: OrchestratorSpec, lead: RunContext) -> None:
    """Tell clients how the board stands now, where the team has one."""
    rules = rules_of(parent, lead)
    if rules is not None and rules.board is not None:
        lead.emit("board.changed", pieces=pieces(lead))


def beside(parent: OrchestratorSpec, lead: RunContext, own: Call) -> str:
    """What a member that begins reads of the rest of the work: the whole board, or only who else is at work where
    members just have notes."""
    rules = own.rules
    if rules.board is None and rules.notes is None:
        return ""
    others = [p for p in pieces(lead) if p["call"] is None or teamwork(lead).under(lead).get(p["call"]) is not own]
    if rules.board is None:
        others = [p for p in others if p["status"] in ("working", "running", "queued")]
    lines = [_line(p) for p in others if p["status"] != "suggested"]
    if not lines:
        return ""
    more = [f"- and {len(lines) - SHOWN} more"] if len(lines) > SHOWN else []
    head = "The other pieces of the team's work:" if rules.board is not None else "At work beside you now:"
    return "\n\n" + "\n".join([head, *lines[:SHOWN], *more])


def _line(piece: dict[str, Any]) -> str:
    need = " ".join(str(piece["need"]).split())
    status = f"waits for {', '.join(piece['waits_for'])}" if piece["waits_for"] else piece["status"]
    return (f"- {piece['call'] or piece['id']} ({piece['member']}): {shortened(need, SHOWN_CHARS)}"
            f" [{status}]")


class SuggestStep(Strict):
    need: str = Field(description="What is needed, with the references it builds on, never how to find it")
    why: str = Field(description="Why the question can't be answered well without it, in a sentence")
    member: str | None = Field(default=None, description="The member best placed for it, if you know")


@tells_why_not
async def suggest_step(need: str, why: str, runtime: Runtime, member: str | None = None) -> str:
    """Suggest a further piece of work that the team's task needs and that is neither yours nor anyone's yet. The lead
    reads it beside your report and decides. Don't wait for it, and don't do it yourself."""
    ctx = current(runtime)
    call = teamwork(ctx).of(ctx)
    if call is None or call.lead is None or call.rules.board is None:
        raise KeystoneError("you work for no team here", fix="name it in your report")
    others: dict[str, str] = ctx.service("other_members") or {}
    if member is not None and member not in {*others, call.member}:
        raise KeystoneError(f"'{member}' is no member", fix=f"there are: {', '.join([*others, call.member])}; or none")
    own, book = call.id.rpartition(".")[2], ledger(call.lead)
    if sum(1 for s in book.suggested if s.by == own) >= call.rules.board.suggestions:
        raise KeystoneError("you suggested all a call may", fix="name what else is missing in your report")
    said = [qualify_data(text, own) for text in (checked(runtime, need), checked(runtime, why, REASON_CHECKS))]
    if outside_sources(ctx, under=call.id):
        said = [fence(text, own, "suggestion") for text in said]
    book.suggested.append(Suggestion(f"new{len(book.suggested) + 1}", own, said[0], said[1], member))
    lead_spec = call.lead.services.get("spec")
    if isinstance(lead_spec, OrchestratorSpec):
        moved(lead_spec, call.lead)
    return "Noted: the lead decides on it with your report. Go on with your own task."


def suggested_by(lead: RunContext, call_id: str) -> list[dict[str, Any]]:
    """What a call suggested, as its lead reads it beside the report."""
    return [{"id": s.id, "need": s.need, "why": s.why, "member": s.member} for s in ledger(lead).suggested
            if s.by == call_id and not s.taken]


def board_tools() -> list[BaseTool]:
    return [own_tool(suggest_step, schema=SuggestStep)]
