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

from keystone.computer.asking import acts, question
from keystone.computer.computers import Computer, Computers, Desk
from keystone.computer.config import OWN_CHOICES, ComputerConfig, OwnChoices
from keystone.computer.machine import ComputerRefusedError
from keystone.core.addresses import GivenAddresses, count_page, host_of, on_site, shut_sites
from keystone.core.errors import KeystoneError
from keystone.core.fencing import fence
from keystone.core.holding import Shown, heard, hold, refused, view_of
from keystone.core.principal import ANONYMOUS
from keystone.core.question import NO_SAID, YES_SAID, agreed, asked, for_themselves, this_step, wait_for, without_yes
from keystone.core.results import Result
from keystone.core.run import RunContext, current
from keystone.core.sources import outside_sources
from keystone.core.strict import Strict
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.units import normalize_unit
from keystone.core.words import phrase

SCREENS = "screens"
"""The service with the pictures of the screen this run has taken, by number."""
GO_ON, ENTERED, DONE = phrase("Go on"), phrase("Entered"), phrase("Done")
IN_HAND = phrase("You have the computer in hand. Tell me when I can go on.")
SECRET = phrase("{site} asks for {what}. Type it here: it goes into the page, and I don't see it.")
MAY_USE_SCREEN = phrase("May I use mouse and keyboard on the whole screen of the computer in this chat, whatever is "
                        "open there?")
MAY_TRY = phrase("{site} asks for a human. May I try to get through, or do you want to do it yourself?")
CAPTCHA_TRIES = 6
"""Calls that may work on one captcha before it goes to the person: one with pictures takes several."""
LEAVE_IT = ("a captcha on this page asks for a human: hand_over the computer to the person for it, and don't touch it "
            "yourself")
MET = {"person": LEAVE_IT,
       "ask": "a captcha on this page asks for a human. When you use it, the person is asked whether you may; or "
              "hand_over the computer to them",
       "agent": "a captcha on this page asks for a human. You may work on it; hand_over the computer when you don't "
                "get through"}
"""What an agent is told of one, as `captchas` says."""
WITHOUT = phrase("Go on without this page")
ASKED_ENOUGH = 2
"""How often one chat has the person get through something on one site."""
CLOSED = ("{site} is closed to agents here. You may read the page the person opened there, and nothing more: open, "
          "click and type nothing on it")
CLOSED_BY_THEM = ("the person closed {site} to their agents. Leave it: use another source, or say what couldn't be "
                  "reached")
YOURS = phrase("{why} The computer is yours; tell me when you are done.")
SCREEN = "the whole screen"
"""Stands for a site where the person said yes to everything on the screen."""
KEPT_PICTURES = 4
PERSON_THERE = frozenset({"browser_ask_secret", "hand_over", "screen_act"})
ACTS = frozenset({"browser_act", "terminal", "screen_act"})
"""Those that may change something out there."""
"""Tools a run with nobody there doesn't have."""
SHOWN_NAMES = 12
NOTHING = "(it printed nothing)"
_FIGURE = re.compile(r"^[ \t]*(?P<name>[^\W\d][^\n:=]{0,60}?)(?:[ \t]*=[ \t]*|[ \t]*:[ \t]+)"
                     r"(?P<number>-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)"
                     r"[ \t]*(?P<unit>%|[^\W\d][\w:%]{0,20})?[ \t]*$", re.MULTILINE)
_PER_CENT = re.compile(r"(?:^|_)(?:pct|percent)$", re.IGNORECASE)


class PageStep(Strict):
    do: Literal["click", "type", "choose", "press", "attach", "hover", "scroll", "back", "wait", "tab"]
    ref: str | None = Field(default=None, description="the element, as the page gives it: e12")
    text: str | None = Field(default=None, description=(
        "type: what the field should hold; choose: the option; press: a key such as Enter; attach: a file's path; "
        "scroll: up or down; wait: seconds, or words, until the page shows them; tab: its number"))


class ScreenStep(Strict):
    do: Literal["click", "double_click", "right_click", "move", "drag", "type", "press", "scroll", "wait"]
    x: int | None = Field(default=None, ge=0, le=1000, description="from the left, in thousandths of the width")
    y: int | None = Field(default=None, ge=0, le=1000, description="from the top, in thousandths of the height")
    to_x: int | None = Field(default=None, ge=0, le=1000, description="drag: where to")
    to_y: int | None = Field(default=None, ge=0, le=1000)
    text: str | None = Field(default=None, description=(
        "type: the text; press: keys such as Control+S; scroll: up or down; wait: seconds"))


Wants = Literal["sign_in", "captcha", "payment", "other"]
"""What the computer is handed over for, so that an app can show it for what it is."""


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
            await found.give("agent")
            raise ComputerRefusedError("the person had the computer and has given it back: things may have changed. "
                                       "Look again before you go on")
        return found

    async def desk(self, ctx: RunContext) -> Desk:
        return (await self.computer(ctx)).desk(ctx.thread_id)

    def allowed(self, ctx: RunContext, computer: Computer, said: str, *, site: str | None = None) -> None:
        """Go on only with the person's yes, to this and nothing else: the page may have moved on while they read.
        `site`: where it holds from then on."""
        if not self.can_ask or ctx.alone:
            raise ComputerRefusedError("that needs the person's yes, and nobody can be asked here. Say what is left "
                                       "for them to do")
        step = this_step()
        before = computer.questions.get(step)
        computer.questions[step] = said
        yes, answer = agreed(ctx, said, YES_SAID, NO_SAID, themselves=True)
        del computer.questions[step]
        if before != said:
            raise ComputerRefusedError("the page or the computer changed while the person was asked, so their answer "
                                       "was not to this. Nothing was done: look again, then try again")
        if not yes:
            raise ComputerRefusedError(f"nothing was done. {without_yes(answer, NO_SAID)}")
        if site is not None:
            computer.allowed.add((ctx.thread_id or "", site))

    def rules(self, ctx: RunContext) -> ComputerConfig:
        """What counts for this person: the project's settings, and over them their own."""
        own: OwnChoices | None = ctx.service(OWN_CHOICES)
        return own.over(self.config) if own else self.config

    def open_to_us(self, ctx: RunContext, url: str) -> None:
        if on_site(url, self.computers.blocked):
            raise ComputerRefusedError(CLOSED.format(site=host_of(url)))
        self.left_alone(ctx, url)

    def left_alone(self, ctx: RunContext, url: str) -> None:
        own: OwnChoices | None = ctx.service(OWN_CHOICES)
        if own and on_site(url, own.closed):
            raise ComputerRefusedError(CLOSED_BY_THEM.format(site=host_of(url)))

    def captcha(self, ctx: RunContext, computer: Computer, site: str, *, may_ask: bool) -> bool:
        """Whether the agent may work on the captcha it is about to touch, as `captchas` says. False: not in this call,
        whose one question was another (`may_ask`)."""
        way, tried = self.rules(ctx).captchas, computer.tried.get(site, 0)
        if way == "person" or tried >= CAPTCHA_TRIES:
            raise ComputerRefusedError(LEAVE_IT)
        if way == "ask" and tried == 0:
            if not may_ask:
                return False
            try:
                self.allowed(ctx, computer, ctx.display.say(MAY_TRY, site=site))
            except ComputerRefusedError as exc:
                raise ComputerRefusedError(f"{exc.message} Now {LEAVE_IT}") from exc
        computer.tried[site] = tried + 1
        return True

    def page(self, ctx: RunContext, found: dict[str, Any], tool: str, *, typed: Sequence[str] = ()) -> Shown:
        """A page as the agent reads it, held so that its figures can be cited. All that the site chose, such as the
        names of its files, stands inside the fence. `typed`: what the agent wrote there, which the page may repeat."""
        try:
            self.left_alone(ctx, found["url"] or "")  # a page may lead to another site
        except ComputerRefusedError as exc:
            return _told(exc, "Not shown")
        value = {"url": found["url"], "title": found["title"], "text": found["text"]}
        if not (reached := found.get("reached", True)):
            del value["url"]  # nobody was there: an address that is held may be opened and shown as a link
        theirs = ["The person opened this page themselves: say so where you use it."] \
            if on_site(found["url"] or "", self.computers.blocked) else []
        result = hold(ctx, value, kind="web", source=tool, args={"url": found["url"], "typed": [*typed]}, lists={},
                      caveats=theirs, fresh_at=dt.datetime.now(dt.UTC))
        text, most = found["text"], self.config.page_chars
        notes = [found["stopped"], *theirs] if found.get("stopped") else theirs[:]
        notes += [MET[self.rules(ctx).captchas]] if found.get("captcha") and self.can_ask else []
        if len(text) > most:
            text = text[:most].rsplit("\n", 1)[0]
            notes.append(f"the page goes on: find the rest with read_back('{result.id}', search='...')")
        seen = [f"url: {found['url']}", f"title: {found['title']}"]
        seen += [f"what went wrong: {found['wrong']}"] if found.get("wrong") else []
        seen += [f"file saved: {path}" for path in found.get("saved", [])]
        if len(found["tabs"]) > 1:
            seen.append("tabs: " + "; ".join(f"{i}{' (this one)' if t['current'] else ''} {t['title'][:60]}"
                                             for i, t in enumerate(found["tabs"])))
        cite = f"Cite it as {{{result.id}.url}} in each sentence that uses it." if reached else \
            "That site was not reached, so there is nothing to cite."
        head = (f"{result.id}: the page as it is now. {cite} "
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


async def _delivered(ctx: RunContext, title: str, files: dict[str, bytes]) -> Result:
    """Files of the computer, handed over with the chat's artifacts by whoever keeps those here."""
    keeper = ctx.service("artifacts")
    if keeper is None:
        raise ComputerRefusedError("no files are kept here")
    kept: Result = await keeper.deliver(ctx, title, files)
    return kept


def _told(exc: KeystoneError, done: str = "Not done") -> Shown:
    return refused(f"{done}: {exc.advice}")


def _reading(work: _Work) -> list[BaseTool]:
    async def browser_open(url: str, runtime: Runtime) -> Shown:
        """Open an address in the browser of your computer, and read the page. Give it by reference
        ({w1.results[0].url}) or exactly as the person or a page wrote it. Of any site you know, you may open the
        front page (https://www.example.com) and go on from there: do so when a search finds nothing."""
        ctx, address = current(runtime), url
        try:
            given = GivenAddresses(ctx, messages_of(runtime), work.rules(ctx).act_on)
            address = given.found(url)
            work.open_to_us(ctx, address)
            if host_of(address) in shut_sites(ctx):
                raise KeystoneError(f"{host_of(address)} let nobody in a moment ago",
                                    fix="go on with other pages, and say that this one could not be read")
            count_page(ctx, work.config.pages)
            desk = await work.desk(ctx)
            found = await desk.ask("open", url=address)
        except KeystoneError as exc:
            ctx.emit("computer.not_opened", site=host_of(address), why=exc.message)
            return _told(exc, "Not opened")
        ctx.emit("computer.used", part="browser", did=f"opened {host_of(address)}")
        return work.page(ctx, found, "browser_open")

    async def browser_look(runtime: Runtime) -> Shown:
        """Read the page the browser shows now."""
        ctx = current(runtime)
        try:
            return work.page(ctx, await (await work.desk(ctx)).ask("look"), "browser_look")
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
            desk = await work.desk(ctx)
            planned = [s.model_dump(exclude_none=True) for s in steps]
            there = await desk.ask("where", steps=planned)
            if (url := there["url"]) is None:
                return refused("No page is open yet: browser_open one first.")
            site = host_of(url)
            work.open_to_us(ctx, url)
            if ctx.alone and acts(desk, planned, work.config.always_ask):
                return refused("Nobody is there in this run, so nothing is typed or pressed. To read what a link leads "
                               "to, open its address. Say what is left to do.")
            if (ask := question(desk, planned, url, ctx.thread_id, work.rules(ctx), ctx.display)) is not None:
                work.allowed(ctx, desk.computer, ask[0], site=site if ask[1] else None)
            captcha = bool(there.get("captcha")) and work.captcha(ctx, desk.computer, site, may_ask=ask is None)
            found = await desk.ask("act", steps=planned, site=site or None, captcha=captcha)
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
            desk = await work.desk(ctx)
            if not work.can_ask:
                return refused("Nobody can be asked here. Say what is left for the person to do.")
            url = (await desk.ask("where"))["url"]
            site = host_of(url or "")
            no = ctx.display.say(NO_SAID)
            payload = asked(ctx, ctx.display.say(SECRET, site=site, what=what), [ctx.display.say(ENTERED), no])
            payload["secret"] = {"ref": ref, "site": site}
            if wait_for(for_themselves(payload)).strip().casefold() == no.casefold():
                return refused("The person did not enter it. Go on without, or say what is left to do.")
            return work.page(ctx, await desk.ask("look"), "browser_look")
        except KeystoneError as exc:
            return _told(exc)

    if not work.can_ask or work.config.signs_in != "form":
        act = _tool(browser_act)
        instead = "leave a page alone that wants them" if work.config.signs_in == "never" else \
            "hand_over the computer for them"
        act.description = act.description.replace("use browser_ask_secret for them", instead)
        return [act]
    return [_tool(browser_act), _tool(browser_ask_secret)]


def browser_tools(work: _Work) -> list[BaseTool]:
    return [*_reading(work), *_acting(work)]


def terminal_tools(work: _Work) -> list[BaseTool]:
    async def terminal(command: str, runtime: Runtime, seconds: int = 60) -> Shown:
        """Run a shell command on your computer (Linux, bash, Python). You start in a folder of your own:
        files stay there for later chats, and downloads of the browser are in Downloads. Print each figure you will
        give as a line of its own, `name: value unit` (loans: 12 count, share: 10.8 %): it can then be cited by its
        name. `seconds`: the most it may take."""
        ctx = current(runtime)
        try:
            computer = await work.computer(ctx)
            folder = ctx.service("folder") if ctx.principal.user_id != ANONYMOUS.user_id else None
            if folder:
                await folder.laying.lay(computer.owner, computer)
        except KeystoneError as exc:
            return _told(exc)
        done = await asyncio.to_thread(computer.machine.execute, f"bash -c {shlex.quote(command)}",
                                       timeout=max(1, min(seconds, work.config.command_s)))
        ctx.emit("computer.used", part="terminal", did=command[:120])
        ended = {0: "", 124: f" It was stopped after {seconds} seconds.",
                 137: " It was ended, most likely because it needs more memory than there is."}.get(
                     done.exit_code or 0, f" It ended with {done.exit_code}.")
        if folder:
            kept, not_kept = await folder.laying.fetch(computer.owner, computer, by=ctx.frame.agent,
                                                       thread=ctx.thread_id, outside=bool(outside_sources(ctx)))
            ended += f" Now in the person's folder: {', '.join(kept)}." if kept else ""
            ended += f" Not kept in the person's folder: {'; '.join(not_kept)}." if not_kept else ""
            for path in kept:
                ctx.emit("folder.saved", path=path, by=ctx.frame.agent, how="program")
        values, units = printed(done.output)
        value = {**values, "text": done.output or NOTHING}
        result = hold(ctx, value, kind="tool", source="terminal", args={"command": command}, units=units, lists={},
                      outside=True, by_code=True)
        named = f" Cite as {', '.join(f'{{{result.id}.{name}}}' for name in list(values)[:SHOWN_NAMES])}." \
            if values else ""
        head = (f"{result.id}: what it printed.{ended}{named} To give the person another figure, print it again as "
                "`name: value unit`.")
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
            return view_of(ctx, await _delivered(ctx, title or name, {name: got.content}))
        except KeystoneError as exc:
            return _told(exc)

    made = _tool(terminal)
    if work.config.machine == "docker":
        sites = ", ".join(work.config.terminal_sites) if work.config.internet else ""
        made.description += f" Of the internet it reaches only {sites}." if sites else " It has no internet."
    if work.config.machine == "ready":
        made.description = made.description.replace("files stay there for later chats", (
            "files stay there while you work and are gone some time later"))
        made.description += " It has no internet."
    if work.computers.shared:
        made.description += (" The person's folder lies in `files`: what you write there is kept, for later chats and "
                             "their other agents too. A file there that another agent wrote is not yours to change.")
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
            desk = await work.desk(ctx)
            work.left_alone(ctx, (await desk.ask("where", screen=True))["url"] or "")
            return work.screen(ctx, await desk.ask("screen"))
        except KeystoneError as exc:
            return _told(exc)

    async def screen_act(steps: list[ScreenStep], runtime: Runtime) -> Shown:
        """Use mouse and keyboard anywhere on the screen, then see it. For programs, and for pages the browser tools
        can't work. Places are thousandths: x 500, y 500 is the middle."""
        ctx = current(runtime)
        try:
            desk = await work.desk(ctx)
            chat, placed = (ctx.thread_id or "", SCREEN), [pixels(s) for s in steps]
            there = await desk.ask("where", steps=placed, screen=True)
            work.open_to_us(ctx, there["url"] or "")
            asks = False
            if work.config.confirm != "never" and chat not in desk.computer.allowed and any(
                    s.do not in ("move", "scroll", "wait") for s in steps):
                work.allowed(ctx, desk.computer, ctx.display.say(MAY_USE_SCREEN), site=SCREEN)
                asks = True
            captcha = bool(there.get("captcha")) and work.captcha(
                ctx, desk.computer, host_of(there["url"] or ""), may_ask=not asks)
            found = await desk.ask("point", steps=placed, captcha=captcha)
        except KeystoneError as exc:
            return _told(exc)
        ctx.emit("computer.used", part="screen", did=", ".join(s.do for s in steps)[:120])
        said = f"{found['done']} of {len(steps)} steps were done; then: {found['wrong']}. " if found["wrong"] else ""
        if hit := found.get("hit"):
            said += f"On the page: {'; '.join(hit)}. If that isn't what you meant, say so and don't claim it. "
        return work.screen(ctx, found, said)

    return [_tool(screen_look), _tool(screen_act)]


def hand_over_tool(work: _Work) -> BaseTool:
    async def hand_over(why: str, runtime: Runtime, wants: Wants = "other") -> Shown:
        """Give the computer to the person for something only they can or should do: signing in, a puzzle that asks for
        a human, a payment. Say what to do. `wants`: which of these it is. You go on when they give it back, from the
        page they leave."""
        ctx = current(runtime)
        if wants == "sign_in" and work.config.signs_in == "never":
            return refused("Nobody signs in here. Use a page that is open to all, or say what can't be reached.")
        try:
            computer = await work.computers.ready(ctx.principal, ctx.thread_id)
            desk = computer.desk(ctx.thread_id)
            url = (await desk.ask("where", for_person=True))["url"]
            site, without = host_of(url or ""), ctx.display.say(WITHOUT)
            if site and computer.walls.get((ctx.thread_id, site), 0) >= ASKED_ENOUGH:
                return refused(f"The person was asked {ASKED_ENOUGH} times for {site} already. Go on without it, and "
                               "say what couldn't be reached.")
            await computer.give("person", ctx.thread_id)
            payload = asked(ctx, ctx.display.say(YOURS, why=why.strip()), [ctx.display.say(DONE), without])
            payload["computer"] = "person"
            payload["wall"] = {"wants": wants, "url": url, "site": site}
            said = wait_for(for_themselves(payload))
            await computer.give("agent")
            computer.walls[ctx.thread_id, site] = computer.walls.get((ctx.thread_id, site), 0) + 1
            if said.strip().casefold() == without.casefold():
                computer.walls[ctx.thread_id, site] = ASKED_ENOUGH
                return refused(f"The person wants you to go on without {site or 'this page'}. Don't open it again: use "
                               "another source, or say what couldn't be reached.")
        except KeystoneError as exc:
            return _told(exc)
        return refused(f"The person has given the computer back and said: {said}. Look at it before you go on.")

    return _tool(hand_over)


def printed(output: str) -> tuple[dict[str, int | float], dict[str, str]]:
    """The figures a command printed as `name: value unit`, by their names, and their units. A name printed twice stands
    for neither, and a word that is no unit makes the line a sentence."""
    found: dict[str, int | float] = {}
    units: dict[str, str] = {}
    twice = set()
    for line in _FIGURE.finditer(output):
        unit = normalize_unit(line["unit"]) if line["unit"] else None
        if line["unit"] and unit is None:
            continue
        name = re.sub(r"\W+", "_", line["name"]).strip("_")
        if unit or _PER_CENT.search(name):
            units[name] = unit or "percent"
        twice |= {name} & set(found)
        number = line["number"].replace(",", "")
        found[name] = float(number) if "." in number or "e" in number.lower() else int(number)
    left = {name: value for name, value in found.items() if name not in twice | {"text"}}
    return left, {name: unit for name, unit in units.items() if name in left}


def _tool(function: Any) -> BaseTool:
    return own_tool(function, holds=True, needs_person=function.__name__ in PERSON_THERE,
                    lasting=function.__name__ in ACTS)


def computer_tools(computers: Computers, parts: Sequence[str], *, can_ask: bool) -> list[BaseTool]:
    work = _Work(computers, can_ask=can_ask)
    made = {"browser": browser_tools, "terminal": terminal_tools, "screen": screen_tools}
    tools = [tool for part, make in made.items() if part in parts for tool in make(work)]
    return [*tools, hand_over_tool(work)] if can_ask and {"browser", "screen"} & set(parts) else tools
