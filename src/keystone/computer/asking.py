"""What an agent may do on a page without asking. Reading is free; typing and clicking on a site wait for the person's
word, once for each site and chat, and a button that buys, sends or deletes waits each time. A page can talk an agent
into anything, so this is decided here and not by the agent."""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import takewhile
from typing import TYPE_CHECKING, Any

from keystone.computer.config import ComputerConfig
from keystone.computer.machine import ComputerRefusedError
from keystone.core.addresses import host_of, on_site
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.words import phrase

if TYPE_CHECKING:
    from keystone.computer.computers import Computer

READING = frozenset({"scroll", "back", "wait", "tab", "hover"})
STEPS = {"click": phrase("click {what}"), "type": phrase("type “{text}” into {what}"),
         "choose": phrase("choose “{text}” in {what}"), "press": phrase("press {text}"),
         "attach": phrase("give the page the file {text}")}
"""Each stands in a list, after `MAY_ACT` or `ON_SITE`."""
THE_PAGE, THIS_PAGE, NAMELESS = phrase("the page"), phrase("this page"), phrase("a field without a name")
TICKED, NOT_TICKED, EMPTY = phrase("{} ticked"), phrase("{} not ticked"), phrase("{} EMPTY")
MAY_ACT = phrase("May I type and click on {site} in this chat? First I would {steps}.")
ON_SITE = phrase("On {site}: {steps}. Shall I?")
ON_FORM = phrase("On {site}: {steps}. The page holds: {fields}. Shall I?")
NAME = 80
"""Of a name on the page, what the person is shown: a page could write a whole letter there. What is typed or stands
in a field is shown whole, since a yes is to all of it."""
_NAMED = r'(?: "(?P<name>(?:[^"\\]|\\.)*)")?'
_FIELD = re.compile(r"^(?P<in>\s*)- '?(?P<role>textbox|searchbox|spinbutton|combobox|checkbox|radio|switch)"
                    rf"{_NAMED}[^:]*(?::\s*(?P<value>.*))?$")
_CHOSEN = re.compile(r'^\s*- option "(?P<name>(?:[^"\\]|\\.)*)"[^\n]*\[selected\]')
_INSIDE = re.compile(rf"^\s*- (?!/)[\w-]+{_NAMED}[^:]*(?::\s*(?P<value>.*))?$")


def _named(name: str) -> str:
    return f"“{name if len(name) <= NAME else name[:NAME] + '…'}”"


def _said(computer: Computer, step: dict[str, Any], display: Display) -> str:
    """A step in words the person can judge."""
    role, name = computer.element(step.get("ref"))
    return display.say(STEPS[step["do"]], what=_named(name) if name else role or display.say(THE_PAGE),
                       text=str(step.get("text") or ""))


def weighty(computer: Computer, step: dict[str, Any], names: Sequence[str]) -> bool:
    """Whether a step can't be taken back, as far as the name of what it presses tells. A file given is given."""
    if step["do"] == "attach":
        return True
    if step["do"] not in ("click", "press"):
        return False
    called = computer.element(step.get("ref"))[1]
    return any(re.search(rf"\b{re.escape(n)}\b", called, re.IGNORECASE) for n in names)


def acts(computer: Computer, steps: Sequence[dict[str, Any]], names: Sequence[str]) -> list[dict[str, Any]]:
    """The steps that do more than read. A link only leads to another page, unless it leads nowhere (then the page's
    code waits for the click) or is called like a button that counts."""
    return [s for s in steps if s["do"] not in READING
            and not (s["do"] == "click" and computer.leads(s.get("ref")) and not weighty(computer, s, names))]


def filled(page: str, display: Display = DEFAULT_DISPLAY) -> list[str]:
    """What the fields of a page hold, as the person reads it before they say yes."""
    found: list[str] = []
    lines = page.splitlines()
    for n, line in enumerate(lines):
        if not (field := _FIELD.match(line)):
            continue
        name = _named(field["name"]) if field["name"] else display.say(NAMELESS)
        within = list(takewhile(lambda one: len(one) - len(one.lstrip()) > len(field["in"]), lines[n + 1:]))
        if field["role"] in ("checkbox", "radio", "switch"):
            found.append(display.say(TICKED if "[checked]" in line else NOT_TICKED, name))
        elif field["role"] == "combobox":
            chosen = [_bare(o["name"]) for one in within if (o := _CHOSEN.match(one))]
            found += [f"{name} {', '.join(chosen) or _bare(field['value'])}"] if chosen or field["value"] else []
        else:
            holds = _bare(field["value"]) or _written(within)
            found.append(f"{name} {holds}" if holds else display.say(EMPTY, name))
    return found


def _written(within: Sequence[str]) -> str:
    """What stands in a field that holds paragraphs of its own, as those of mail programs do."""
    parts = [_bare(one["value"] or one["name"]) for line in within if (one := _INSIDE.match(line))]
    return " ".join(part for part in parts if part)


def _bare(value: str | None) -> str:
    return (value or "").strip().strip('"')


def question(computer: Computer, steps: Sequence[dict[str, Any]], url: str | None, thread: str | None,
             config: ComputerConfig, display: Display) -> tuple[str, bool] | None:
    """What to ask the person before these steps, and whether a yes holds for the site from then on. None: nothing.
    What a `ref` stands for must be known: a button nobody can name could be the one that pays."""
    unknown = [s["ref"] for s in steps if s.get("ref") and not computer.element(s["ref"])[0]]
    if unknown:
        raise ComputerRefusedError(f"{', '.join(unknown)}: not on the page as you last read it. Look again")
    acting = acts(computer, steps, config.always_ask)
    if not acting:
        return None
    site = host_of(url) if url and url.startswith(("http://", "https://")) else ""  # else a page of the browser's own
    said = {"site": site or display.say(THIS_PAGE), "steps": "; ".join(_said(computer, s, display) for s in acting)}
    grave = [s for s in acting if weighty(computer, s, config.always_ask)]
    if grave:
        fields = "; ".join(filled(computer.page, display))
        return (display.say(ON_FORM, **said, fields=fields) if fields else display.say(ON_SITE, **said)), False
    known = bool(site) and (thread or "", site) in computer.allowed
    if config.confirm == "never" or on_site(url or "", config.act_on) or known:
        return None
    return display.say(MAY_ACT, **said), True
