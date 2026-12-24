"""A live call. Each thing the person says is a question in their chat, worked on and checked like any other; what they
hear is the opening of the checked answer.

- They hear at once that they were heard, by a line made ahead, and from time to time what goes on.
- When they speak, the call is silent at once. If it was a cough, a sign that they listen, or the call's own voice
  coming back from their loudspeaker, it goes on where it was.
- What they say while agents work stops the work, takes its place or is given to the working agent (`meaning`). The rest
  of a sentence that was taken for over too early goes the same way.
- An action is approved only by the words agreed for it, said after all of it was read out. Else it waits in the chat.

Sound is held in memory for as long as it is needed, and never kept or logged."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Sequence

from keystone.core.errors import KeystoneError, told
from keystone.core.plugins import ImplSpec, build_impl
from keystone.voice.calls.activity import ACTIVITY
from keystone.voice.calls.lines import CallLines, lines_of
from keystone.voice.calls.listening import Always, Listening, Turn
from keystone.voice.calls.meaning import Meant, few, is_echo, meaning, plain
from keystone.voice.calls.mouth import Mouth, Ready
from keystone.voice.calls.parts import Line, News, Waiting, Work
from keystone.voice.config import CallsConfig
from keystone.voice.languages import ENGLISH
from keystone.voice.providers import Heard
from keystone.voice.voice import Voice
from keystone.voice.words import pieces

log = logging.getLogger("keystone.voice")

NOTHING_CAME_S = 0.5
"""What a line's None stands for."""
LOOK_AROUND_S = 0.2
LONGER = 1.5
"""How much longer each time it is quiet before a caller is told that the work goes on."""


class Call:
    def __init__(self, voice: Voice, line: Line, work: Work, *, person: str, language: str | None = None,
                 by: str | None = None, ready: Ready | None = None) -> None:
        """`person`: whose turn the call takes at the models. `language`: the one it begins in (default: the first of
        `voice.languages`); it then follows theirs. `by`: the voice they chose. `ready`: lines made before, shared by
        the calls of a server."""
        self.voice, self.line, self.work, self.person = voice, line, work, person
        self.config = voice.config.calls or CallsConfig()
        self.language = language or next(iter(voice.config.languages), ENGLISH)
        self.ready = ready or Ready(voice)
        self.mouth = Mouth(voice, line, self.ready, by)
        config = self.config
        self.ears = Listening(
            build_impl(config.activity) if isinstance(config.activity, ImplSpec) else ACTIVITY.get(config.activity)(),
            Always(config.pause_seconds) if config.turn_end is None else build_impl(config.turn_end),
            self._write_down, self._began, self._so_far, lambda: self.mouth.speaking, self.mouth.echo.theirs)
        self.waits: Waiting | None = None
        """What the chat waits for."""
        self._asked_here = False
        """They were asked it aloud, and what they say next is the answer."""
        self.question = ""
        self._turns: asyncio.Queue[Turn] = asyncio.Queue()
        self._later: list[str] = []
        self._member = ""
        self._state, self._last_line = "", ""
        self._since = time.monotonic()
        self._making: asyncio.Task[None] | None = None
        self._patience = config.tell_after_seconds

    async def run(self) -> str:
        """Talk until they hang up. Why it ended: `hung_up`, `quiet`, `time`, or `failed`."""
        self._make_ready()
        parts = {asyncio.create_task(part, name=name) for name, part in (
            ("hung_up", self._listen()), ("news", self._hear_news()), ("turns", self._take_turns()),
            ("mouth", self.mouth.run()), ("around", self._look_around()))}
        try:
            ended, _ = await asyncio.wait(parts, return_when=asyncio.FIRST_COMPLETED)
            for part in ended:
                if (exc := part.exception()) is not None:
                    log.error("a call broke off", exc_info=exc)
                    return "failed"
            around = next((part for part in ended if part.get_name() == "around"), None)
            return "hung_up" if around is None else str(around.result())
        finally:
            self.ears.close()
            left = [*parts, *([self._making] if self._making is not None else [])]
            for part in left:
                part.cancel()
            await asyncio.gather(*left, return_exceptions=True)

    # what they say

    async def _listen(self) -> None:
        async for sound in self.line.sound():
            if sound == "hush":  # the work goes on
                await self.mouth.drop()
            elif (turn := await self.ears.feed(sound, NOTHING_CAME_S)) is not None:
                self._turns.put_nowait(turn)

    async def _began(self) -> None:
        if not self._wary:
            await self.mouth.pause()
        await self._tell_state()

    @property
    def _wary(self) -> bool:
        """What it says was paused for nothing before: only words make it silent then. Else it would stop at each cough,
        or at its own first word again and again."""
        return self.mouth.speaking and self.mouth.last is not None and self.mouth.last.disturbed

    async def _write_down(self, sound: bytes) -> Heard:
        try:
            return await self.voice.hear(sound)
        except KeystoneError as exc:
            await self._failed(exc.code, exc.message, exc.fix)
            return Heard("")

    async def _so_far(self, heard: Heard) -> None:
        if self.ears.over_us and is_echo(heard.text, self.mouth.lately):
            self.mouth.echo.learn(ours=True)
            self.ears.drop()
            self.mouth.go_on()
        elif heard.text:
            if not (self._wary and few(heard.text)):
                await self.mouth.pause()
            await self.line.show("heard", text=heard.text, final=False)

    async def _take_turns(self) -> None:
        while True:
            turn = await self._turns.get()
            try:
                await self._taken(turn)
            except KeystoneError as exc:
                await self._failed(exc.code, exc.message, exc.fix)
            except Exception as exc:
                log.exception("something said in a call could not be worked on")
                await self._failed(*told(exc))
            if not self.ears.turns.speaking and self._turns.empty():
                self.mouth.go_on()

    async def _taken(self, turn: Turn) -> None:
        text = turn.heard.text
        nobody = not text or (turn.over_us and is_echo(text, self.mouth.lately))
        self.mouth.echo.learn(ours=nobody)
        if nobody:
            return
        self.mouth.asked_at = time.monotonic() - turn.quiet
        if not few(text):  # `okay` is said in many languages
            self.language = turn.heard.language or self.voice.language(text)
            self._make_ready()
        await self.line.show("heard", text=text, final=True)
        if self.waits is not None and self._asked_here:
            await self._settle(self.waits, text, in_time=not turn.over_us)
            return
        meant: Meant = "add"
        if self.work.going or self.waits is not None or few(text):
            meant = await meaning(self.voice.keystone.models, self.config.model, text, self._goes_on(),
                                  person=self.person, over=self.mouth.lately if turn.over_us else "")
        if meant == "add" and self.work.going:
            await self._add(text)
        elif meant != "aside":
            await self._turn_to(text, meant)

    async def _add(self, text: str) -> None:
        """Give the working agent what they said; what it takes no more is their next question."""
        await self.mouth.drop("line")
        if await self.work.add(text):
            self._say_line(self.lines.noted)
        elif self.work.going:
            self._later.append(text)
        else:
            await self._ask(text)

    async def _turn_to(self, text: str, meant: Meant) -> None:
        """Leave what is being said, and what goes on or waits where they don't want it, for this."""
        broken = await self.mouth.drop()
        if meant == "add" and self.waits is not None:
            await self._asked(self.waits)
            return
        if meant != "add" and (self.work.going or self.waits is not None):
            self.waits = None
            await self.work.stop()
            if meant == "stop":
                self._say_line(self.lines.stopped)
        if meant != "stop":
            await self._ask(text, interrupted=broken.heard if broken and broken.kind == "answer" else None)

    def _goes_on(self) -> str:
        if self.work.going:
            return f"the assistant works on this question: {self.question}"
        if self.waits is not None:
            return f"the assistant can't go on before they decide this on their screen: {self.waits.question}"
        if self.mouth.busy and self.mouth.last is not None:
            return f"the assistant was saying: {' '.join(self.mouth.last.pieces)}"
        return "nothing; the assistant waits for a question"

    async def _ask(self, text: str, interrupted: str | None = None) -> None:
        self.question, self._member = text, ""
        self._say_one_of(self.lines.working)
        self._patience = self.config.tell_after_seconds
        await self.work.ask(text, interrupted=interrupted)

    async def _settle(self, waiting: Waiting, text: str, *, in_time: bool) -> None:
        """What they were asked is answered by what they say; an action only by words that can mean nothing else, once
        all of it was read out to them."""
        self._asked_here = False
        lines, answer = self.lines, text if not waiting.action else self._decided(text)
        asked = self.mouth.last
        read_out = in_time and asked is not None and asked.kind == "question" and asked.whole
        await self.mouth.drop()
        if answer is None or (answer is True and not read_out):
            self._say_line(lines.not_here)
            return
        self.waits = None
        if not await self.work.settle(waiting, answer):
            await self._ask(text)
        elif waiting.action:
            self._say_line(lines.approved if answer else lines.refused)
        else:
            self._say_one_of(lines.working)

    def _decided(self, text: str) -> bool | None:
        said = plain(text)
        for answer, words in ((True, self.lines.yes), (False, self.lines.no)):
            if said in {plain(w) for w in words}:
                return answer
        return None

    # what happens in the chat

    async def _hear_news(self) -> None:
        async for news in self.work.news():
            await self._heard_of(news)
            await self._tell_state()

    async def _heard_of(self, news: News) -> None:
        if news.kind == "began":
            self.waits, self._since = None, time.monotonic()
        elif news.kind == "member":
            self._member = news.text
        elif news.kind == "answer":
            await self._answer(news.text)
        elif news.kind == "waits" and news.waiting is not None:
            await self._asked(news.waiting)
        elif news.kind == "failed":
            await self._failed("run.failed", news.text)
        elif news.kind == "unread":
            self._later.append(news.text)
        if self._later and not self.work.going and news.kind != "waits":
            later, self._later = " ".join(self._later), []
            await self._ask(later)

    async def _answer(self, text: str) -> None:
        language = self.voice.language(text)
        words = self.voice.words(text, short=True, language=language)
        await self.line.show("answer", text=text, more=words.more)
        self.mouth.say("answer", pieces(words, soon=True), language)

    async def _asked(self, waiting: Waiting) -> None:
        """Ask them aloud. What can't be said as a whole, takes the screen or is a secret is for the chat."""
        lines, language = self.lines, self.voice.language(waiting.question)
        words = self.voice.words(waiting.question, language=language)
        here = waiting.by_voice and not waiting.secret and not words.more and bool(words.text)
        if waiting.action:
            here = here and self.config.approvals and bool(lines.yes and lines.to_approve)
        self.waits, self._asked_here = waiting, here
        await self.line.show("waits", id=waiting.id, action=waiting.action, by_voice=here)
        if not here:
            self._say_line(lines.typed if waiting.secret else lines.not_here)
            return
        said = pieces(words)
        if waiting.action:
            said.append(lines.to_approve.format(yes=lines.yes[0], no=next(iter(lines.no), "")))
        elif waiting.options:
            said.append(self._options(waiting.options))
        self.mouth.say("question", said, language)

    def _options(self, options: Sequence[str]) -> str:
        *first, last = options
        return f"{', '.join(first)} {self.lines.either} {last}?" if first and self.lines.either else (
            f"{', '.join(options)}?")

    async def _failed(self, code: str, reason: str, fix: str | None = None) -> None:
        await self.line.show("error", code=code, reason=reason, fix=fix)
        self._say_line(self.lines.failed)

    # what it says by itself

    @property
    def lines(self) -> CallLines:
        return lines_of(self.language, self.config.lines, self.voice.keystone.display)

    def _make_ready(self) -> None:
        """Have the lines of their language made ahead."""
        lines = self.lines
        fixed = [*lines.working, *lines.still, lines.stopped, lines.noted, lines.failed, lines.not_here, lines.approved,
                 lines.refused]
        if self._making is None or self._making.done():
            self._making = asyncio.create_task(self.ready.make(filter(None, fixed), self.language, self.mouth.by))

    def _say_line(self, line: str) -> None:
        if line and not self.mouth.has(line):
            self.mouth.say("line", [line], self.language)

    def _say_one_of(self, lines: Sequence[str]) -> None:
        """One of these, not the one that was said last, unless something is being said already."""
        left = [line for line in lines if line != self._last_line] or list(lines)
        if left and not self.mouth.busy:
            self._last_line = random.choice(left)  # noqa: S311 - no secret
            self._say_line(self._last_line)

    async def _look_around(self) -> str:
        """Tell them what goes on when it has been quiet for long, and end a call that nobody uses."""
        began = time.monotonic()
        while time.monotonic() - began < self.config.most_minutes * 60:
            await asyncio.sleep(LOOK_AROUND_S)
            await self._tell_state()
            if self.mouth.busy or self.ears.turns.speaking or not self._turns.empty():
                continue
            quiet = time.monotonic() - max(self.mouth.quiet_since, self.mouth.asked_at, self._since)
            if self.work.going and quiet >= self._patience:
                self._tell_what_goes_on()
            elif not self.work.going and quiet >= self.config.quiet_minutes * 60:
                return "quiet"
        return "time"

    def _tell_what_goes_on(self) -> None:
        member, self._member = self._member, ""
        self._patience *= LONGER
        if member and self.lines.asking:
            self._say_line(self.lines.asking.format(member=member))
        else:
            self._say_one_of(self.lines.still)
        self._since = time.monotonic()

    async def _tell_state(self) -> None:
        state = ("hearing" if self.ears.turns.speaking else "speaking" if self.mouth.speaking
                 else "thinking" if self.work.going else "listening")
        if state != self._state:
            self._state = state
            await self.line.show("state", state=state)
