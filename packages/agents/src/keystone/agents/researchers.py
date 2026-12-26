"""A member that looks into the questions of a research, with tools of its own. It reports as always; what cites
something from outside, and is there, becomes evidence."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from keystone.agents.evidence import Due, Found, Ledger, evidence_of
from keystone.agents.frame import reserve_call_id
from keystone.agents.members import Team
from keystone.agents.phases import PIECES, Give, handing_in
from keystone.agents.workflow import PhaseTeam, call_apart, used_up
from keystone.core.check import call_prefixes
from keystone.core.fencing import fence
from keystone.core.hashing import fingerprint
from keystone.core.run import RunContext
from keystone.core.specparts import SourceSettings
from keystone.core.specs import AgentSpec, OrchestratorSpec
from keystone.verify.render import qualify_data

KNOWN = 12
"""Findings a further question is told, so that they are not looked up again."""
NOT_FOUND = "not_found"
NO_SOURCE = "nothing came back that a source says"
_GIVES = [Give(name=NOT_FOUND, what="what of the question no source answered")]
_NEED = """{asks}

This is one question of a piece of research ("{title}"). Report what sources say on it, and nothing beyond it:
- The few findings that answer it, one statement each, with the passage it stands in cited right behind it.
- Keep the strength of the source: what may be, what is planned and what one party claims is reported as that.
- Where sources disagree, report both sides.
- What you didn't find in a source is no finding: put it into `not_found`."""


@dataclass
class Researcher:
    ctx: RunContext
    team: Team
    parent: OrchestratorSpec
    member: str
    model: str | None
    title: str
    leave_out: Sequence[str]
    ledger: Ledger

    async def find(self, due: Sequence[Due], found: Found) -> None:
        team = PhaseTeam(self.team, self._own())

        async def look(one: Due) -> None:
            kept = await self._one(one, team)
            made = [e for says in kept.get("findings") or [] if (e := evidence_of(one.question, says, self.ctx))]
            found.evidence += made
            found.doubted += kept.get("doubted", 0)
            missing = [str(said) for said in (kept.get("problem"), kept.get(NOT_FOUND)) if said]
            if not missing and not made:
                # a statement that was left out is not repeated here, or it would find its way into the answer
                why = "" if kept.get("doubted") else "; ".join(kept.get("flags") or [])
                missing = [NO_SOURCE + (f" ({why})" if why else "")]
            found.missing += [(one.question, said) for said in missing]

        await asyncio.gather(*map(look, due))

    def _own(self) -> AgentSpec:
        """The member as it works here: it says what it didn't find, and its findings are compared with their
        sources."""
        spec = handing_in(self.team.spec(self.member), _GIVES)
        if spec.ending is None or spec.ending.sources is not None:
            return spec
        return spec.model_copy(update={"report": spec.ending.model_copy(update={
            "sources": SourceSettings(model=self.model)})})

    async def _one(self, one: Due, team: Team) -> dict[str, Any]:
        """What came of one question: the report, by the references of the agent. It is kept: after a crash it is not
        looked into again."""
        ctx = self.ctx
        kept: dict[str, dict[str, Any]] = ctx.services.setdefault(PIECES, {})
        need = _NEED.format(asks=one.asks, title=self.title)
        if known := [e.reads for e in self.ledger.evidence if e.question == one.question][-KNOWN:]:
            need += "\n\nKnown already, so look for what goes beyond it:\n" + fence(
                "\n".join(f"- {k}" for k in known), "evidence")
        if self.leave_out:
            need += "\n\nNot to be looked into: " + "; ".join(self.leave_out)
        key = fingerprint(["research", ctx.frame.call_id, self.member, one.asks], 24)
        if key in kept:
            return kept[key]
        if why := used_up(ctx):
            return {"problem": why}
        outcome = await call_apart(ctx, team, self.parent, self.member, need,
                                   reserve_call_id(ctx, call_prefixes(self.parent)[self.member]))
        if outcome.status != "done":
            return {"problem": outcome.error or "it was handed on to somebody else"}
        report = outcome.final.get("object") or {}
        doubted = set(outcome.final.get("doubted") or [])
        findings = report.get("findings") or []
        said = [f for i, f in enumerate(findings) if f"findings[{i}]" not in doubted]
        kept[key] = {"findings": qualify_data(said, outcome.call_id), NOT_FOUND: report.get(NOT_FOUND),
                     "doubted": len(findings) - len(said), "flags": list(outcome.final.get("flags") or [])}
        if ctx.keeper is not None:
            await ctx.keeper.save()
        return kept[key]
