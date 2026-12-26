"""Who writes artifacts: an agent of its own for each one, whose report is the kind's spec. It sees the brief and the
sources, not the chat, and its draft goes through the same checks and corrections as any report."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from functools import partial

from keystone.agents.build import Builder
from keystone.agents.frame import reserve_call_id
from keystone.agents.handover import hand_over
from keystone.agents.members import run_agent
from keystone.artifacts import ArtifactKind, ArtifactsConfig, make_artifact_tool
from keystone.artifacts.maker import Artifacts, Draft, Order
from keystone.artifacts.tool import NAME
from keystone.computer import PageBrowser
from keystone.computer.config import ContainerConfig
from keystone.context.prompts import SIGNS
from keystone.core.check import tool_not_installed
from keystone.core.errors import Problem, setting_problem
from keystone.core.holding import view_of
from keystone.core.references import held_for
from keystone.core.results import Result
from keystone.core.run import RunContext
from keystone.core.specparts import WORKER_CHECKS, ReportSettings
from keystone.core.specs import AgentSpec, WorkerSpec
from keystone.core.state import TRIAL
from keystone.tools import register_tool
from keystone.verify.protocols import CHECKS as ALL_CHECKS

WRITERS_TOOLS = ("query", "calculate")
"""For a figure or a list the sources hold only in parts: adding up by month, a share, the rows of one group."""
CHECKS = {**WORKER_CHECKS, "artifact": "send_back"}

WRITER = """\
You write the contents of a file for a person: {description}. Code lays it out and makes the file; you decide what \
it says and shows.

How you work:
- Everything comes from the results held for you. Cite a figure by its reference in braces, for example {p1.total} or \
{p1.rows[0].amount}, and name a list as {p1.rows}; code puts in the values, units and rows. Never type a figure, \
also not in words: "two branches", "half" and "eight months" are figures too. """ + SIGNS + """
- The readers see neither references nor ids, and were not in the chat: write what things are, in their words.
- When the brief needs a figure or a list that is not held as such (a sum by month, a share, one group's rows), get \
it with query or calculate first, then cite that.
- Say only what the sources show. `caveats` are for what the brief asks and the sources do not hold, and for what \
would mislead a reader who did not know it. Most files need none.
- Finish by calling submit_report with the contents. If the check refuses it, correct every listed problem in one \
edit_report call."""

register_tool(NAME)(lambda **settings: make_artifact_tool(Artifacts(**settings)))


def writer_for(kind: ArtifactKind, config: ArtifactsConfig, caller: AgentSpec | None) -> WorkerSpec:
    """The agent that writes this kind's spec, on the settings' model or on that of the one who asked."""
    model, effort = (config.model, None) if config.model or caller is None else (caller.model, caller.effort)
    return WorkerSpec(name=f"{kind.name}_writer", description=kind.about,
                      model=model, effort=config.effort or effort, base_prompt=WRITER,
                      prompt="\n\n".join(filter(None, [kind.guide, config.guide])) or None, tools=list(WRITERS_TOOLS),
                      handoff=False, context={"recall": {"enabled": False}},
                      report=ReportSettings(schema_=kind.spec, checks={**CHECKS, **config.checks},
                                            attempts=config.attempts))


def _request(ctx: RunContext, child: RunContext, order: Order) -> str:
    """What the writer is told: the brief, the sources as they are held for it, and the version to change."""
    sources = " ".join(f"{{{ref}}}" for ref in order.sources)
    parts = [order.brief.strip()]
    if order.title:
        parts.append(f"Its title: {order.title}")
    if question := ctx.service("question"):
        parts.append(f'The person\'s question, as they asked it: "{str(question).strip()}"')
    if order.beside:
        parts.append("\n".join(["Made at the same time by others, so not needed here:",
                                *(f"- {one}" for one in order.beside)]))
    if order.before:
        parts.append("The version to change. Keep everything the request does not change, and submit it whole:\n"
                     + json.dumps(order.before, ensure_ascii=False))
    given = hand_over(ctx, child, "\n".join([order.brief, sources, json.dumps(order.before or {})]))
    held: dict[str, Result] = {r.id: r for ref in order.sources if (r := held_for(ref, child.results)) is not None}
    if held:
        parts.append("Made from:\n" + "\n".join(view_of(child, result)[0] for result in held.values()))
    if given:
        parts.append(given)
    return "\n\n".join(parts)


def equip(artifacts: Artifacts, builder: Callable[[], Builder], docker: ContainerConfig) -> None:
    """Gives the area what it can't have from below it: who writes the specs, and the browser its config names."""
    artifacts.write = artifacts.write or SpecWriter(builder, artifacts)
    if artifacts.config.browser == "docker":
        artifacts.browser = artifacts.browser or PageBrowser(docker)


class SpecWriter:
    """Runs a writer for an order (`Artifacts.write`)."""

    def __init__(self, builder: Callable[[], Builder], artifacts: Artifacts) -> None:
        self.builder = builder
        self.artifacts = artifacts

    async def __call__(self, ctx: RunContext, order: Order) -> Draft:
        spec = writer_for(order.kind, self.artifacts.config, ctx.service("spec"))
        call_id = reserve_call_id(ctx, order.kind.name.replace("-", "_").rstrip("0123456789") or "file")
        child = ctx.child(spec.name, call_id)
        child.services[TRIAL] = partial(self.artifacts.tried, child, order)
        final = await run_agent(spec, child, _request(ctx, child, order), self.builder())
        return Draft(final, child)


def artifact_problems(agents: Mapping[str, AgentSpec], config: ArtifactsConfig) -> list[Problem]:
    """What making files still needs on this machine, and checks that aren't there."""
    known = sorted(ALL_CHECKS.names())
    return tool_not_installed(NAME, agents, "artifacts", "reportlab") + [
        setting_problem("artifacts.checks", f"there is no check '{name}'", f"known: {', '.join(known)}")
        for name in config.checks if name not in known]
