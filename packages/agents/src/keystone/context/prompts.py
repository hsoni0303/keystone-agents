"""System prompts assembled by code in a fixed order, the same from run to run, so that the model server's prefix cache
holds:

1. keystone's base prompt for the agent's kind, then the rule for outside content (every agent gets it, with its own
   base prompt too)
2. the pack's prompt and the agent's own prompt, then its lessons
3. the definitions sections handed to this agent
4. the glossary's term index
5. when to ask its advisor, and what its answer is graded for
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from keystone.core.check import is_prompt_file
from keystone.core.fencing import FENCE_RULE

SIGNS = ('A figure shows its own sign: where it is or may be negative, write "changed by" before it, not "fell by" or '
         '"a loss of".')

IN_WORDS = ("A number that stands in the words of a page or document has no reference of its own: write it as it "
            "stands there, with that source behind it: 48 hours ({s1.passages[0].text}). Don't write around it.")

SCOPE = """\
Answer what was asked and stop there: no shares, comparisons, breakdowns or background that nobody asked for, and no \
tool calls to work them out. What the reader must know to read the answer rightly still belongs in it. What the person \
says of the answer itself holds to the letter: where they want only some, the others are not named, not even to say \
that they are left out."""

WORKER = """\
You are {label}, one member of a team of agents. {description}

How you work:
- Use your tools to find what the task needs. Each tool result is held by code under an id such as p1; its figures are \
cited by reference in braces, for example {{p1.total}} or {{p1.rows[0].amount}}.
- Never type a figure yourself. Write the reference and code puts in the value, its unit and format. To combine \
figures, use the calculator tools; their results are held and cited the same way.
- {in_words}
- {signs}
- {scope}
- If a tool result says it was cut short, say so; do not claim anything about rows you did not get.
- {finish}"""

ORCHESTRATOR = """\
You are {label}, the lead of a team of agents. {description}

How you work:
- Decide what the question needs. For a simple question answer it directly with your tools; for a larger one make a \
short plan, then give each part to the member best placed for it with delegate (several at once when independent). \
Name in a request the references of what the member should build on: it gets those results with it.
- Members report back with findings citing references such as {{sales1.p1.total}}. Cite those references; never type \
a figure yourself. Code renders every figure with its unit.
- {in_words}
- {signs}
- {scope}
- When reports disagree or a part failed, say so or try again; do not paper over it.
- {finish}"""

FINISH = {
    "worker": "Finish by calling submit_report with your findings, each citing references, plus caveats and open "
              "questions. If the check refuses it, correct every listed problem in one edit_report call.\n"
              "- Answer the part you were asked for. Name what another member has the data for in `not_mine`. Only "
              "when nothing of the request is yours, call hand_off, before any other work.",
    "orchestrator": "Finish by calling submit_answer: a short summary, {holds}caveats, and what could not be "
                    "covered. If the check refuses it, correct every listed "
                    "problem in one edit_answer call.",
}
FIELDS_FINISH = ("Finish by calling submit_report with the fields it asks for, each in as few words as it takes, and "
                 "nothing that they don't ask for. If the check refuses it, correct every listed problem in one "
                 "edit_report call.\n- Only when nothing of the request is yours, call hand_off, before anything else.")
HOLDS = {"key_figures": "the key figures by reference, ", "tables": "tables by list reference, "}
"""What the instruction to finish names of an answer's optional parts."""
SUMMARY_ONLY = " Your answer is its summary: what the person has to know stands there, once."
PLAIN_FINISH = "Finish by writing your answer as text, with each figure as its reference in braces."
BASE_PROMPTS = {"worker": WORKER, "orchestrator": ORCHESTRATOR}

ADVISED = """\
You have an advisor, a stronger model that reads all of your work: ask_advisor. When a question has conditions to \
meet, rules to apply or more than one thing to look up, ask it once you have looked around and before you settle on \
an answer; ask again when you are stuck. Do what it says as long as your tools bear it out. Don't ask it for what one \
tool call answers, nor for small talk."""


AWAY = ("The tools of '{server}' can't be reached at the moment, so you don't have them. Where a request needs them, "
        "say that plainly instead of answering without them.")


@dataclass
class PromptParts:
    kind: str = "worker"
    label: str = "an agent"
    description: str = ""
    base: str | None = None
    plain: bool = False
    fields: bool = False
    """It hands in the fields of a phase and no report around them."""
    parts: list[str] | None = None
    """The optional parts its answer may hold; None for all."""
    pack_prompt: str | None = None
    agent_prompt: str | None = None
    lessons: list[str] = field(default_factory=list)
    definitions: dict[str, str] = field(default_factory=dict)
    term_index: str | None = None
    advised: bool = False
    """It has an advisor to ask."""
    criteria: list[str] = field(default_factory=list)
    """What somebody else checks the answer for."""
    away: str | None = None
    """The MCP server it lacks the tools of, since that doesn't answer."""

    def authored(self) -> list[str]:
        """What the project itself wrote in it: the numbers of its rules ("take off 15 minutes") are given ones."""
        return [p for p in (self.base, self.pack_prompt, self.agent_prompt, *self.lessons, *self.definitions.values())
                if p]


def _finish(kind: str, parts: list[str] | None) -> str:
    holds = "".join(said for name, said in HOLDS.items() if parts is None or name in parts)
    return FINISH[kind].format(holds=holds) + (SUMMARY_ONLY if parts is not None else "")


def assemble(parts: PromptParts) -> str:
    """The system prompt, part by part in the fixed order."""
    if parts.base is not None:  # a person's own text may hold other braces
        base = parts.base.replace("{label}", parts.label).replace("{description}", parts.description)
    else:
        kind = parts.kind if parts.kind in BASE_PROMPTS else "worker"
        base = BASE_PROMPTS[kind].format(label=parts.label, description=parts.description, signs=SIGNS, scope=SCOPE,
                                         in_words=IN_WORDS,
                                         finish=PLAIN_FINISH if parts.plain else FIELDS_FINISH if parts.fields
                                         else _finish(kind, parts.parts))
    sections = [base.strip(), FENCE_RULE]
    sections += [p.strip() for p in (parts.pack_prompt, parts.agent_prompt) if p and p.strip()]
    if parts.lessons:
        sections.append("What earlier work taught:\n" + "\n".join(f"- {lesson}" for lesson in parts.lessons))
    if parts.definitions:
        sections.append("Definitions:\n\n" + "\n\n".join(f"## {h}\n{t.strip()}" for h, t in parts.definitions.items()))
    if parts.away:
        sections.append(AWAY.format(server=parts.away))
    if parts.term_index:
        sections.append(f"Terms with set meanings here (look one up with define): {parts.term_index}")
    if parts.advised:
        sections.append(ADVISED)
    if parts.criteria:
        sections.append("Before it goes out, somebody else checks what you hand in for this, where it applies:\n"
                        + "\n".join(f"- {c}" for c in parts.criteria))
    return "\n\n".join(sections)


def read_prompt(prompt: str | None, root: Path | None = None) -> str | None:
    """A prompt given inline, or read from a `.md`/`.txt` file relative to `root`."""
    if not prompt:
        return None
    if is_prompt_file(prompt):
        return (Path(prompt) if root is None else root / prompt).read_text(encoding="utf-8")
    return prompt
