"""Who the person is and how they like to work, a line for each thing: those they asked to be remembered, and those
learned from their questions once a few have gathered. A line they change is theirs from then on; one they delete is not
written again."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from keystone.context.own import own_words
from keystone.core.clock import own_zone, zone_of
from keystone.core.errors import NotFoundError
from keystone.core.hashing import new_id
from keystone.core.holding import refused
from keystone.core.principal import Principal, public_thread
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime
from keystone.core.turns import Turns
from keystone.core.words import phrase
from keystone.memory.config import ProfileConfig
from keystone.memory.kind import Answered, Change, Edit, Item, MemoryKind, MemoryRefused
from keystone.memory.learning import (
    CHANGE,
    LEARN,
    TIDY,
    NewLine,
    ProfileChanges,
    T,
    Tidied,
    Written,
    contradicting,
    written,
)
from keystone.memory.offering import offer
from keystone.memory.shelf import Shelf, Value, now
from keystone.verify.numbers import given_numbers, written_numbers

log = logging.getLogger("keystone.memory")
ASKS = phrase("Remember this for next time? {}")
NAME = "remember"
READ_AT_ONCE = 60
"""Questions read in one go; of more, the newest."""
READ_AGAIN = 40
"""Questions kept once they were read: what comes back is only seen beside them."""
QUESTION_CHARS = 1000
"""Of a question, what is read to learn from it."""
INSTEAD_S = 6
"""How long the person waits for that model call at most."""
REMOVED, ASKED, NOTES = "removed", "asked", "notes"
"""What is kept beside the lines: those not to be learned again, the questions, and how far the learning is."""
LAST, STATE = "last", "state"
"""The notes: the last change that was offered, and when it last learned."""
_NUMBERED = re.compile(r"\[(\d+)\]|\bline (\d+)\b")


def key_of(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).casefold().encode()).hexdigest()[:12]


def _newest(asked: Mapping[str, Value], most: int) -> dict[str, Value]:
    """The oldest of them first."""
    return dict(sorted(asked.items(), key=lambda kv: datetime.fromisoformat(kv[1]["at"]))[-most:])


def _told(asked: Sequence[Value], first: int) -> str:
    return "\n".join(f"({n}) {datetime.fromisoformat(v['at']):%A %d %B, %H:%M}: {' '.join(v['question'].split())}"
                     for n, v in enumerate(asked, first))


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def rests(line: NewLine, asked: Sequence[Value], days: int) -> bool:
    """Whether the questions a learned line names are there, are of enough days, and have the words it quotes."""
    named = [asked[n - 1] for n in line.questions if 0 < n <= len(asked)]
    quoted = _plain(line.said)
    return (bool(quoted) and any(quoted in _plain(v["question"]) for v in named)
            and len({v["at"][:10] for v in named}) >= days)


def times_of(asked: Sequence[Value]) -> set[float]:
    """The numbers that say when these were asked, as somebody would put it: "around noon" for 11:56. A habit is told
    with its time, so in a line about them these are no figures."""
    numbers: set[int] = set()
    for at in (datetime.fromisoformat(v["at"]) for v in asked):
        numbers |= {at.day, at.minute, *(step * round(at.minute / step) % 60 for step in (5, 15, 30))}
        for hour in (at.hour, at.hour + 1):
            numbers |= {hour % 24, hour % 12 or 12}
    return {float(n) for n in numbers}


class Profile(MemoryKind):
    label = phrase("What is known of you")
    adds = told = tidies = True

    def __init__(self, config: ProfileConfig | None = None) -> None:
        self.config = config or ProfileConfig()
        self.parts = {name: part.label or name.replace("_", " ").capitalize()
                      for name, part in self.config.parts.items()}
        self._learning: set[tuple[str, ...]] = set()
        self._writing = Turns()

    async def load(self, shelf: Shelf) -> list[Value]:
        return self._sorted(await shelf.all())

    def _sorted(self, lines: Mapping[str, Value]) -> list[Value]:
        """What they asked for first, then part by part, the oldest first."""
        place: dict[str | None, int] = {part: i for i, part in enumerate(self.config.parts)} | {None: -1}
        return sorted(({**v, "id": k} for k, v in lines.items()),
                      key=lambda v: (place.get(v.get("part"), len(place)), v["at"]))

    def say(self, loaded: Any, question: str) -> str | None:
        if not loaded:
            return None
        return ("What you know of the person from before. Use it where it makes this answer better for them, without "
                "telling them so; what they say now wins:\n" + "\n".join(f"- {v['text']}" for v in loaded))

    def _item(self, key: str, value: Value) -> Item:
        return Item(id=key, kind=self.name, title=value["text"], part=value.get("part"), at=value["at"],
                    changed_at=value["changed_at"], source=value["source"], editable=["title"],
                    before=self.before(value),
                    chat=public_thread(value["from"]) if value.get("from") else None)

    async def items(self, shelf: Shelf) -> list[Item]:
        return [self._item(key, value) for key, value in (await shelf.all()).items()]

    def checked(self, text: str) -> str:
        return self.line(text, self.config.max_chars)

    async def _put(self, shelf: Shelf, text: str, *, part: str | None = None, source: str = "person",
                   old: Value | None = None, thread: str | None = None, replaced: Value | None = None) -> Item:
        value: Value = {"text": text, "part": part, "source": source, "at": old["at"] if old else now(),
                        "changed_at": now(), "from": thread, "replaced": replaced}
        await shelf.put(key_of(text), value)
        if source == "person":
            await shelf.beside(REMOVED).drop(key_of(text))
        return self._item(key_of(text), value)

    async def _remove(self, shelf: Shelf, id: str, text: str) -> None:
        """Gone, and not to be learned again."""
        await shelf.beside(REMOVED).put(id, {"text": text})
        await shelf.drop(id)

    async def add(self, shelf: Shelf, values: Mapping[str, Any]) -> Item:
        return await self.save(shelf, str(values.get("title") or values.get("text") or ""))

    async def save(self, shelf: Shelf, text: str, *, thread: str | None = None, instead: str | None = None) -> Item:
        """Keep a line, in the place of the one with the id `instead`, if any."""
        text, have = self.checked(text), await shelf.all()
        gone = have.get(instead) if instead and instead != key_of(text) else None
        own = [k for k, v in have.items() if v["source"] == "person" and not (gone and k == instead)]
        if len(own) >= self.config.most and key_of(text) not in own:
            raise MemoryRefused(f"{self.config.most} lines are kept already", fix="delete one first")
        if gone is not None and instead is not None:
            await self._remove(shelf, instead, gone["text"])
        return await self._put(shelf, text, old=have.get(key_of(text)), thread=thread,
                               replaced=self.replaced(instead, gone) if gone and instead else None)

    async def take_back(self, shelf: Shelf, id: str) -> Item | None:
        back = await super().take_back(shelf, id)
        if back is not None:
            await shelf.beside(REMOVED).drop(back.id)
        return back

    async def contradicted(self, shelf: Shelf, text: str, person: Principal) -> str | None:
        """The id of the line that can't hold beside this new one. None when there is none, or when nobody could say in
        time: then both stay."""
        lines = [v for v in self._sorted(await shelf.all()) if v["id"] != key_of(text)]
        if not lines:
            return None
        try:
            async with asyncio.timeout(INSTEAD_S):
                line = await contradicting(self.memory.models, self.config.model, [v["text"] for v in lines], text,
                                           person.user_id)
        except Exception as exc:
            log.info("whether a line takes the place of another could not be found out: %r", exc)
            return None
        return str(lines[line]["id"]) if line is not None and 0 <= line < len(lines) else None

    async def change(self, shelf: Shelf, id: str, values: Mapping[str, Any]) -> Item:
        old = await self.one(shelf, id)
        text = self.checked(str(values.get("title") or old["text"]))
        if key_of(text) != id:
            await self._remove(shelf, id, old["text"])
        return await self._put(shelf, text, part=old.get("part"), old=old, thread=old.get("from"),
                               replaced=self.replaced(id, old) if key_of(text) != id else None)

    async def drop(self, shelf: Shelf, id: str) -> None:
        await self._remove(shelf, id, (await self.one(shelf, id))["text"])

    async def clear(self, shelf: Shelf) -> None:
        async with self._writing.of(shelf.namespace):
            for one in (*(shelf.beside(name) for name in (ASKED, REMOVED, NOTES)), shelf):
                await one.clear()

    async def forget_chat(self, shelf: Shelf, thread: str) -> None:
        """Its questions are not learned from any more. A line outlives the chat it was said in; the way back goes."""
        async with self._writing.of(shelf.namespace):
            await shelf.beside(ASKED).clear(thread=thread)
            for key, value in (await shelf.all(**{"from": thread})).items():
                await shelf.put(key, value | {"from": None})

    async def keep(self, shelf: Shelf, answered: Sequence[Answered], ctx: RunContext) -> None:
        if not self.config.learn:
            return
        asked = shelf.beside(ASKED)
        for one in (a for a in answered if not a.by_agent):
            await asked.put(f"{one.thread}#{one.n}", {
                "thread": one.thread, "question": one.question[:QUESTION_CHARS],
                "at": one.at.astimezone(own_zone(ctx)).isoformat()})
        waiting = sum(not v.get("read") for v in (await asked.all()).values())
        state = await shelf.beside(NOTES).get(STATE)
        late = state is not None and datetime.fromisoformat(state["at"]) < datetime.now(UTC) - timedelta(
            hours=self.config.after_hours)
        if (waiting >= self.config.every or late) and shelf.namespace not in self._learning:
            self.memory.later(self.learn(shelf, ctx.principal))

    async def learn(self, shelf: Shelf, person: Principal) -> None:
        """Read the questions that gathered, beside those read before. When the model fails they wait, and the next
        question tries again."""
        self._learning.add(shelf.namespace)
        try:
            asked = await shelf.beside(ASKED).all()
            new = _newest({k: v for k, v in asked.items() if not v.get("read")}, READ_AT_ONCE)
            old = _newest({k: v for k, v in asked.items() if v.get("read")}, READ_AGAIN)
            if not new:
                return
            before = self._sorted(await shelf.all())
            removed = [v["text"] for v in (await shelf.beside(REMOVED).all()).values()]
            asked_all = [*old.values(), *new.values()]
            said = (f"Their questions you read before, the oldest first:\n{_told(asked_all[:len(old)], 1) or '(none)'}"
                    f"\n\nTheir new questions:\n{_told(asked_all[len(old):], len(old) + 1)}")
            changes = await self._written(ProfileChanges, LEARN, before, removed, said, person.user_id, waiting=False)
            shown = [a for a in changes.add if a.part in self.config.parts
                     and rests(a, asked_all, self.config.parts[a.part].days)]
            if len(shown) < len(changes.add):
                log.info("%d lines were not learned: no question shows them", len(changes.add) - len(shown))
            changes.add = shown
            theirs = [v["question"] for v in asked_all] + [v["text"] for v in before]
            own = {n for text in theirs for n in given_numbers(text)} | times_of(asked_all)
            async with self._writing.of(shelf.namespace):
                if not (old.keys() | new.keys()) <= (await shelf.beside(ASKED).all()).keys():
                    log.info("nothing was learned: some of the questions were deleted meanwhile")
                    return
                await self._learned(shelf, before, {key_of(r) for r in removed}, changes, own)
                kept = _newest(old | new, READ_AGAIN)
                for key, value in asked.items():
                    if key not in kept:
                        await shelf.beside(ASKED).drop(key)
                    elif not value.get("read"):
                        await shelf.beside(ASKED).put(key, value | {"read": True})
                await shelf.beside(NOTES).put(STATE, {"at": now()})
        finally:
            self._learning.discard(shelf.namespace)

    async def _written(self, form: type[T], how: str, lines: Sequence[Value], removed: Sequence[str], said: str,
                       person: str, *, waiting: bool) -> T:
        shown = [Written(v["text"], v.get("part") or "", fixed=not waiting and v["source"] == "person",
                         since=v["changed_at"][:10] if form is Tidied else "") for v in lines]
        return await written(self.memory.models, self.config.model, form, how=how, parts=self.config.parts, lines=shown,
                             longest=self.config.max_chars, removed=removed, said=said, person=person, waiting=waiting)

    def _edits(self, before: Sequence[Value], changes: ProfileChanges) -> list[Edit]:
        """What the model said, as far as it holds: lines that exist, parts that exist, words that can be kept."""
        there = {n: Edit(id=v["id"], part=v.get("part"), before=v["text"]) for n, v in enumerate(before)}
        edits = [there[n] for n in dict.fromkeys(changes.drop) if n in there]
        wanted = [(there[c.line], c.text) for c in changes.change if c.line in there and c.text != there[c.line].before]
        wanted += [(Edit(part=a.part), a.text) for a in changes.add if a.part in self.config.parts]
        for edit, text in wanted:
            try:
                edits.append(edit.model_copy(update={"after": self.checked(text)}))
            except MemoryRefused as exc:
                log.info("a line was not kept: %s", exc.message)
        return edits

    async def _learned(self, shelf: Shelf, before: Sequence[Value], removed: set[str], changes: ProfileChanges,
                       own: set[float]) -> None:
        """Write what was learned, but for a line the person changed or asked for, one they removed, a number they
        never said, and what a full part has no room for."""
        lines = await shelf.all()
        learned = {v["id"]: v for v in before if v["source"] == "learned"}
        for edit in self._edits(before, changes):
            if edit.id is not None and (edit.id not in learned or lines.get(edit.id, {}).get("changed_at")
                                        != learned[edit.id]["changed_at"]):
                continue
            if edit.after is not None:
                key, part = key_of(edit.after), edit.part
                full = edit.id is None and sum(v.get("part") == part for v in lines.values()) >= self.config.parts[
                    str(part)].most
                if unsaid := written_numbers(edit.after) - own:
                    log.info("a line was not learned: the person never said %s", sorted(unsaid))
                if unsaid or key in removed or key in lines or full:
                    continue
                await self._put(shelf, edit.after, part=part, source="learned", old=learned.get(edit.id or ""))
                lines[key] = {"part": part}
            if edit.id is not None:
                await shelf.drop(edit.id)
                lines.pop(edit.id, None)

    async def propose(self, shelf: Shelf, words: str, person: Principal) -> Change:
        """What these words of the person would change. Nothing does until `apply`."""
        before = self._sorted(await shelf.all())
        said = f"What they told you:\n{' '.join(words.split())[:QUESTION_CHARS]}"
        changes = await self._written(ProfileChanges, CHANGE, before, [], said, person.user_id, waiting=True)
        return await self._offered(shelf, self._edits(before, changes))

    async def tidy(self, shelf: Shelf, person: Principal) -> Change:
        """What would make it shorter and lose nothing that holds. Nothing changes until `apply`."""
        before = self._sorted(await shelf.all())
        if not before:
            return await self._offered(shelf, [])
        said = f"Today is {datetime.now(zone_of(person)):%A, %Y-%m-%d}."
        found = await self._written(Tidied, TIDY, before, [], said, person.user_id, waiting=True)
        return await self._offered(shelf, self._tidied(before, found))

    def _tidied(self, before: Sequence[Value], found: Tidied) -> list[Edit]:
        """The edits, each line in one at most. A line goes for another only when that other one can be kept."""
        left = {n: Edit(id=v["id"], part=v.get("part"), before=v["text"]) for n, v in enumerate(before)}
        edits = []

        def why(said: str) -> str:
            """The reason with a line's own words for its number, which the person never sees."""
            words = dict(enumerate(f"“{v['text']}”" for v in before))
            return _NUMBERED.sub(lambda m: words.get(int(m[1] or m[2]), m[0]), said)

        for one in found.merge:
            lines = [n for n in dict.fromkeys(one.lines) if n in left]
            if not lines or len(lines) < len(set(one.lines)):
                continue
            was = [str(left[n].before) for n in lines]
            try:
                text = self.checked(one.text)
            except MemoryRefused as exc:
                log.info("lines were not merged: %s", exc.message)
                continue
            if written_numbers(text) - {n for line in was for n in given_numbers(line)}:
                log.info("lines were not merged: a number stands in none of them")
                continue
            # the line that reads so already stays, else the first makes room for the new one
            stays = next((n for n, line in zip(lines, was, strict=True) if key_of(line) == key_of(text)), None)
            for n in lines:
                edit = left.pop(n)
                if n != stays:
                    edits.append(edit.model_copy(update={
                        "why": why(one.why), "after": text if stays is None and n == lines[0] else None}))
        edits += [left.pop(gone.line).model_copy(update={"why": why(gone.why)}) for gone in found.drop
                  if gone.line in left]
        return edits

    async def _offered(self, shelf: Shelf, edits: list[Edit]) -> Change:
        change = Change(id=new_id(), edits=edits)
        await shelf.beside(NOTES).put(LAST, change.model_dump())
        return change

    async def apply(self, shelf: Shelf, id: str) -> Change:
        return await self._turn(shelf, id, back=False)

    async def undo(self, shelf: Shelf, id: str) -> Change:
        """Take back the last change that was applied, where its lines are still as it left them."""
        return await self._turn(shelf, id, back=True)

    async def _turn(self, shelf: Shelf, id: str, *, back: bool) -> Change:
        found = await shelf.beside(NOTES).get(LAST)
        if found is None or found["id"] != id or found["done"] != back:
            raise NotFoundError("that change is not there any more", fix="ask for it again")
        change = Change.model_validate(found)
        for edit in change.edits:
            was, becomes = (edit.after, edit.before) if back else (edit.before, edit.after)
            old = await shelf.get(key_of(was)) if was is not None else None
            if was is not None and old is None:
                continue
            if was is not None and becomes != was:
                await self._remove(shelf, key_of(was), was)
            if becomes is not None:
                await self._put(shelf, becomes, part=edit.part, old=old)
        change.done = not back
        await shelf.beside(NOTES).put(LAST, change.model_dump())
        return change

    def tools(self, *, can_ask: bool) -> Sequence[BaseTool]:
        confirm = self.memory.config.confirm
        if confirm != "never" and not can_ask:
            return []

        async def remember(line: str, runtime: Runtime) -> tuple[str, dict[str, Any]]:
            ctx = current(runtime)
            try:
                line = self.checked(line)
            except MemoryRefused as exc:
                return refused(f"Not kept: {exc.advice}")
            shelf = self.memory.of(ctx).shelf(ctx.principal, self.name) if self.memory.knows(ctx.principal) else None

            async def save() -> Item:
                assert shelf is not None
                return await self.save(shelf, line, thread=ctx.thread_id,
                                       instead=await self.contradicted(shelf, line, ctx.principal))

            return await offer(
                self.memory, ctx, ctx.display.say(ASKS, line), save=save,
                ask=confirm == "ask" or (confirm == "own_words" and not own_words(ctx, line)),
                kept="Kept. Say so in a few words.", otherwise="It counts for this chat only.")

        return [StructuredTool.from_function(
            coroutine=remember, name=NAME, response_format="content_and_artifact", description=(
            "Remember something lasting about the person, when they ask you to ('remember that I work on Saturdays') "
            "or tell you how they want to be answered from now on ('always give me the table first'). "
            "What they only mention on the way to a question ('I look after the garden, when is it watered?') is not "
            "for this tool: just answer them. "
            "One short sentence in their words, without 'the user'. "
            + ("They are asked first. " if confirm == "ask" else "")
            + "Not what a word of theirs means, never a figure or a result, and nothing they did not say. Nothing is "
              "remembered without this tool, so never say you will remember something you did not keep."))]
