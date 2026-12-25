"""The tools of an agent with `computer:`: the browser, the terminal, the screen, and handing over to the person. Only
those for the parts it asked for are made."""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import shlex
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Any, Literal

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.artifacts.maker import deliver
from keystone.computer.asking import acts, question
from keystone.computer.computers import Computer, Computers
from keystone.computer.machine import ComputerRefusedError
from keystone.core.addresses import GivenAddresses, count_page, host_of
from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence
from keystone.core.holding import heard, hold, refused, view_of
from keystone.core.question import NO_SAID, YES_SAID, agreed, asked, for_themselves, wait_for
from keystone.core.run import RunContext, current
from keystone.core.strict import Strict
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.words import phrase
from keystone.documents.showing import Shown

SCREENS = "screens"
"""The service with the pictures of the screen this run has taken, by number."""
GO_ON, ENTERED, DONE = phrase("Go on"), phrase("Entered"), phrase("Done")
IN_HAND = phrase("You have the computer in hand. Tell me when I can go on.")
SECRET = phrase("{site} asks for {what}. Type it here: it goes into the page, and I don't see it.")
MAY_USE_SCREEN = phrase("May I use mouse and keyboard on the whole screen of the computer in this chat, whatever is "
                        "open there?")
YOURS = phrase("{why} The computer is yours; tell me when you are done.")
SCREEN = "the whole screen"
"""Stands for a site where the person said yes to everything on the screen."""
KEPT_PICTURES = 4
PERSON_THERE = frozenset({"browser_ask_secret", "hand_over", "screen_act"})
"""Tools a run with nobody there doesn't have."""
SHOWN_NAMES = 12
NOTHING = "(it printed nothing)"
_FIGURE = re.compile(r"^[ \t]*(?P<name>[^\W\d][^\n:=]{0,60}?)(?:[ \t]*=[ \t]*|[ \t]*:[ \t]+)"
                     r"(?P<number>-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)[ \t]*$", re.MULTILINE)


class PageStep(Strict):
    do: Literal["click", "type", "choose", "press", "attach", "hover", "scroll", "back", "wait", "tab"]
    ref: str | None = Field(default=None, description="the element, as the page gives it: e12")
    text: str | None = Field(default=None, description=(
        "type: what the field should hold; choose: the option; press: a key such as Enter; attach: a file's path; "
        "scroll: up or down; wait: seconds; tab: its number"))


class ScreenStep(Strict):
    do: Literal["click", "double_click", "right_click", "move", "drag", "type", "press", "scroll", "wait"]
    x: int | None = Field(default=None, ge=0, le=1000, description="from the left, in thousandths of the width")
    y: int | None = Field(default=None, ge=0, le=1000, description="from the top, in thousandths of the height")
    to_x: int | None = Field(default=None, ge=0, le=1000, description="drag: where to")
    to_y: int | None = Field(default=None, ge=0, le=1000)
    text: str | None = Field(default=None, description=(
        "type: the text; press: keys such as Control+S; scroll: up or down; wait: seconds"))


class _Work:
    """What the tools share."""

    def __init__(self, computers: Computers, *, can_ask: bool) -> None:
        self.computers, self.config, self.can_ask = computers, computers.config, can_ask

    async def computer(self, ctx: RunContext) -> Computer:
        """The person's computer, once it is the agent's to use. While the person has it, the run waits for them."""
        found = await self.computers.ready(ctx.principal, ctx.thread_id)
        if found.hand == "person":
            if not self.can_ask or ctx.alone:
                raise ComputerRefusedError("the person has the computer in hand now")
            wait_for(for_themselves(asked(ctx, ctx.display.say(IN_HAND), [ctx.display.say(GO_ON)])))
            found.hand = "agent"
            raise ComputerRefusedError("the person had the computer and has given it back: things may have changed. "
                                       "Look again before you go on")
        return found

    def allowed(self, ctx: RunContext, said: str, *, lasting: tuple[Computer, str] | None = None) -> None:
        """Go on only with the person's yes."""
        if not self.can_ask or ctx.alone:
            raise ComputerRefusedError("that needs the person's yes, and nobody can be asked here. Say what is left "
                                       "for them to do")
        yes, answer = agreed(ctx, said, YES_SAID, NO_SAID, themselves=True)
        if not yes:
            raise ComputerRefusedError(f"the person answered: {answer}. Nothing was done")
        if lasting is not None:
            computer, site = lasting
            computer.allowed.add((ctx.thread_id or "", site))

    def page(self, ctx: RunContext, found: dict[str, Any], tool: str, *, typed: Sequence[str] = ()) -> Shown:
        """A page as the agent reads it, held so that its figures can be cited. All that the site chose, such as the
        names of its files, stands inside the fence. `typed`: what the agent wrote there, which the page may repeat."""
        value = {"url": found["url"], "title": found["title"], "text": found["text"]}
        result = hold(ctx, value, kind="web", source=tool, args={"url": found["url"], "typed": [*typed]}, lists={},
                      fresh_at=dt.datetime.now(dt.UTC))
        text, most = found["text"], self.config.page_chars
        notes = [found["stopped"]] if found.get("stopped") else []
        if len(text) > most:
            text = text[:most].rsplit("\n", 1)[0]
            notes.append(f"the page goes on: find the rest with read_back('{result.id}', search='...')")
        seen = [f"url: {found['url']}", f"title: {found['title']}"]
        seen += [f"what went wrong: {found['wrong']}"] if found.get("wrong") else []
        seen += [f"file saved: {path}" for path in found.get("saved", [])]
        if len(found["tabs"]) > 1:
            seen.append("tabs: " + "; ".join(f"{i}{' (this one)' if t['current'] else ''} {t['title'][:60]}"
                                             for i, t in enumerate(found["tabs"])))
        head = (f"{result.id}: the page as it is now. Cite it as {{{result.id}.url}} in each sentence that uses it. "
                "Its [ref=…] hold until the page changes." + "".join(f"\nNote: {n}" for n in notes))
        return f"{head}\n{fence(chr(10).join([*seen, text]), tool, 'page')}", {"result_ids": [result.id]}

    def screen(self, ctx: RunContext, found: dict[str, Any], said: str = "") -> Shown:
        """The picture is kept beside the messages, and shown to the model from there. It shows whatever is open."""
        heard(ctx, "screen_look", "the computer's screen")
        taken: dict[int, str] = ctx.services.setdefault(SCREENS, {})
        number = max(taken, default=0) + 1
        taken[number] = found["picture"]
        taken.pop(number - KEPT_PICTURES, None)
        return f"{said}The screen as it is now (picture {number}).", {"screen": number}


def _told(exc: KeystoneError, done: str = "Not done") -> Shown:
    return refused(f"{done}: {exc.advice}")


def _reading(work: _Work) -> list[BaseTool]:
    async def browser_open(url: str, runtime: Runtime) -> Shown:
        """Open an address in the browser of your computer, and read the page. Give it by reference
        ({w1.results[0].url}) or exactly as the person or a page wrote it."""
        ctx = current(runtime)
        try:
            given = GivenAddresses(ctx, messages_of(runtime), work.config.act_on)
            address = given.found(url)
            count_page(ctx, work.config.pages)
            computer = await work.computer(ctx)
            found = await computer.ask("open", url=address)
        except KeystoneError as exc:
            return _told(exc, "Not opened")
        ctx.emit("computer.used", part="browser", did=f"opened {host_of(address)}")
        return work.page(ctx, found, "browser_open")

    async def browser_look(runtime: Runtime) -> Shown:
        """Read the page the browser shows now."""
        ctx = current(runtime)
        try:
            return work.page(ctx, await (await work.computer(ctx)).ask("look"), "browser_look")
        except KeystoneError as exc:
            return _told(exc)

    return [_tool(browser_open), _tool(browser_look)]


def _acting(work: _Work) -> list[BaseTool]:
    async def browser_act(steps: list[PageStep], runtime: Runtime) -> Shown:
        """Use the page: one or several steps in a row, then read what it shows. Put steps together when you need not
        look in between. Before you send a form off, fill in every field it has, and ask the person for what you don't
        know. Passwords and codes are never yours to type: use browser_ask_secret for them."""
        ctx = current(runtime)
        try:
            computer = await work.computer(ctx)
            url = (await computer.ask("where"))["url"]
            if url is None:
                return refused("No page is open yet: browser_open one first.")
            planned = [s.model_dump(exclude_none=True) for s in steps]
            site = host_of(url)
            if ctx.alone and acts(computer, planned, work.config.always_ask):
                return refused("Nobody is there in this run, so nothing is typed or pressed. To read what a link leads "
                               "to, open its address. Say what is left to do.")
            if (ask := question(computer, planned, url, ctx.thread_id, work.config, ctx.display)) is not None:
                work.allowed(ctx, ask[0], lasting=(computer, site) if ask[1] else None)
            found = await computer.ask("act", steps=planned, site=site or None)
        except KeystoneError as exc:
            return _told(exc)
        ctx.emit("computer.used", part="browser", did=f"{found['done']} steps on {site}")
        if found["wrong"]:
            found["stopped"] = f"only {found['done']} of {len(steps)} steps were done; see what went wrong"
        return work.page(ctx, found, "browser_act", typed=[s.text for s in steps if s.text])

    async def browser_ask_secret(ref: str, what: str, runtime: Runtime) -> Shown:
        """Have the person type a password, a code or a card number into a field of the page themselves. You never see
        it. `ref`: the field; `what`: what it is, in a few words."""
        ctx = current(runtime)
        try:
            computer = await work.computer(ctx)
            if not work.can_ask:
                return refused("Nobody can be asked here. Say what is left for the person to do.")
            url = (await computer.ask("where"))["url"]
            site = host_of(url or "")
            no = ctx.display.say(NO_SAID)
            payload = asked(ctx, ctx.display.say(SECRET, site=site, what=what), [ctx.display.say(ENTERED), no])
            payload["secret"] = {"ref": ref, "site": site}
            if wait_for(for_themselves(payload)).strip().casefold() == no.casefold():
                return refused("The person did not enter it. Go on without, or say what is left to do.")
            return work.page(ctx, await computer.ask("look"), "browser_look")
        except KeystoneError as exc:
            return _told(exc)

    return [_tool(browser_act), *([_tool(browser_ask_secret)] if work.can_ask else [])]


def browser_tools(work: _Work) -> list[BaseTool]:
    return [*_reading(work), *_acting(work)]


def terminal_tools(work: _Work) -> list[BaseTool]:
    async def terminal(command: str, runtime: Runtime, seconds: int = 60) -> Shown:
        """Run a shell command on your computer (Linux, bash, Python). You start in a folder of your own: files stay
        there for later chats, and downloads of the browser are in Downloads. Print each figure you will give as a line
        of its own, `name: value`: it can then be cited by its name. `seconds`: the most it may take."""
        ctx = current(runtime)
        try:
            computer = await work.computer(ctx)
        except KeystoneError as exc:
            return _told(exc)
        done = await asyncio.to_thread(computer.machine.execute, f"bash -c {shlex.quote(command)}",
                                       timeout=max(1, min(seconds, work.config.command_s)))
        ctx.emit("computer.used", part="terminal", did=command[:120])
        ended = {0: "", 124: f" It was stopped after {seconds} seconds."}.get(done.exit_code or 0,
                                                                             f" It ended with {done.exit_code}.")
        values = printed(done.output)
        value = {**values, "text": done.output or NOTHING}
        result = hold(ctx, value, kind="tool", source="terminal", args={"command": command}, lists={}, outside=True)
        named = f" Cite as {', '.join(f'{{{result.id}.{name}}}' for name in list(values)[:SHOWN_NAMES])}." \
            if values else ""
        head = (f"{result.id}: what it printed.{ended}{named} To give the person another figure, print it again as "
                "`name: value`.")
        return f"{head}\n{fence(done.output or NOTHING, 'terminal', 'output')}", {"result_ids": [result.id]}

    async def computer_file(path: str, runtime: Runtime, title: str | None = None) -> Shown:
        """Give the person a file from your computer, with the answer."""
        ctx = current(runtime)
        try:
            computer = await work.computer(ctx)
            whole = path if path.startswith("/") else f"{computer.machine.work}/{path}"
            [got] = await asyncio.to_thread(computer.machine.download_files, [whole])
            if got.content is None:
                return refused(f"There is no file {path}: {got.error}.")
            name = PurePosixPath(whole).name
            return view_of(ctx, await deliver(ctx, title or name, {name: got.content}, kind="file"))
        except KeystoneError as exc:
            return _told(exc)

    made = _tool(terminal)
    if work.config.machine == "docker":
        sites = ", ".join(work.config.terminal_sites) if work.config.internet else ""
        made.description += f" Of the internet it reaches only {sites}." if sites else " It has no internet."
    return [made, _tool(computer_file)]


def screen_tools(work: _Work) -> list[BaseTool]:
    def pixels(step: ScreenStep) -> dict[str, Any]:
        width, height = work.config.size
        placed = step.model_dump(exclude_none=True)
        for name, size in (("x", width), ("y", height), ("to_x", width), ("to_y", height)):
            if name in placed:
                placed[name] = min(size - 1, round(placed[name] * size / 1000))
        return placed

    async def screen_look(runtime: Runtime) -> Shown:
        """See the whole screen of your computer as a picture. For web pages the browser tools are quicker and surer."""
        ctx = current(runtime)
        try:
            return work.screen(ctx, await (await work.computer(ctx)).ask("screen"))
        except KeystoneError as exc:
            return _told(exc)

    async def screen_act(steps: list[ScreenStep], runtime: Runtime) -> Shown:
        """Use mouse and keyboard anywhere on the screen, then see it. For programs, and for pages the browser tools
        can't work. Places are thousandths: x 500, y 500 is the middle."""
        ctx = current(runtime)
        try:
            computer = await work.computer(ctx)
            chat = (ctx.thread_id or "", SCREEN)
            if work.config.confirm != "never" and chat not in computer.allowed and any(
                    s.do not in ("move", "scroll", "wait") for s in steps):
                work.allowed(ctx, ctx.display.say(MAY_USE_SCREEN), lasting=(computer, SCREEN))
            found = await computer.ask("point", steps=[pixels(s) for s in steps])
        except KeystoneError as exc:
            return _told(exc)
        ctx.emit("computer.used", part="screen", did=", ".join(s.do for s in steps)[:120])
        said = f"{found['done']} of {len(steps)} steps were done; then: {found['wrong']}. " if found["wrong"] else ""
        if hit := found.get("hit"):
            said += f"On the page: {'; '.join(hit)}. If that isn't what you meant, say so and don't claim it. "
        return work.screen(ctx, found, said)

    return [_tool(screen_look), _tool(screen_act)]


def hand_over_tool(work: _Work) -> BaseTool:
    async def hand_over(why: str, runtime: Runtime) -> Shown:
        """Give the computer to the person for something only they can or should do: signing in, a puzzle that asks for
        a human, a payment. Say what to do. You go on when they give it back."""
        ctx = current(runtime)
        try:
            computer = await work.computers.ready(ctx.principal, ctx.thread_id)
            computer.hand = "person"
            payload = asked(ctx, ctx.display.say(YOURS, why=why.strip()), [ctx.display.say(DONE)])
            payload["computer"] = "person"
            said = wait_for(for_themselves(payload))
            computer.hand = "agent"
        except KeystoneError as exc:
            return _told(exc)
        return refused(f"The person has given the computer back and said: {said}. Look at it before you go on.")

    return _tool(hand_over)


def printed(output: str) -> dict[str, int | float]:
    """The figures a command printed as `name: value`, by their names. A name printed twice stands for neither."""
    found: dict[str, int | float] = {}
    twice = set()
    for line in _FIGURE.finditer(output):
        name = re.sub(r"\W+", "_", line["name"]).strip("_")
        twice |= {name} & set(found)
        number = line["number"].replace(",", "")
        found[name] = float(number) if "." in number or "e" in number.lower() else int(number)
    return {name: value for name, value in found.items() if name not in twice | {"text"}}


def _tool(function: Any) -> BaseTool:
    return own_tool(function, holds=True, needs_person=function.__name__ in PERSON_THERE)


def computer_tools(computers: Computers, parts: Sequence[str], *, can_ask: bool) -> list[BaseTool]:
    work = _Work(computers, can_ask=can_ask)
    made = {"browser": browser_tools, "terminal": terminal_tools, "screen": screen_tools}
    tools = [tool for part, make in made.items() if part in parts for tool in make(work)]
    return [*tools, hand_over_tool(work)] if can_ask and {"browser", "screen"} & set(parts) else tools
