"""`read_chats` and `change_chats`: an agent finds the chats a person had, reads what came of one, and tidies them.
Chats that were asked in as incognito are never among them, nor is the one it is asked in. Deleting takes a yes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Literal

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from keystone.channels.following import STANDS, held_answer, one_of
from keystone.channels.rules import ChannelError, opened_by_agent
from keystone.channels.work import Talk
from keystone.core.display import moment
from keystone.core.errors import KeystoneError
from keystone.core.finding import words_in
from keystone.core.holding import hold, refused, view_of
from keystone.core.question import NO_SAID, YES_SAID, agreed, without_yes
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, own_tool
from keystone.core.views import shortened
from keystone.core.words import phrase

if TYPE_CHECKING:
    from keystone.channels.book import Channels

MOST_LISTED, LONGEST_TITLE = 20, 200
TO_DELETE = phrase("Delete the chat “{name}” for good?")
Shown = tuple[str, dict[str, Any]]
Change = Literal["rename", "pin", "unpin", "archive", "bring_back", "stop", "delete"]
SETS: dict[str, tuple[dict[str, bool], str]] = {
    "pin": ({"pinned": True}, "is pinned"), "unpin": ({"pinned": False}, "is no longer pinned"),
    "archive": ({"archived": True}, "is put away"), "bring_back": ({"archived": False}, "is back in the list")}


class Wanted(BaseModel):
    name: str = Field(description="its title, or the words of it that the person used")
    change: Change = Field(description="archive: put it away, it can be brought back; delete: gone for good")
    title: str = Field(default="", description="rename: the new title")


def chat_tools(channels: Channels) -> list[BaseTool]:
    return [_read_chats(channels), _change_chats(channels)]


async def _talks(ctx: RunContext, channels: Channels, about: str = "") -> list[Talk]:
    found = await channels.at_work().talks(ctx.principal, words_in(about))
    return [t for t in found if t.chat.thread != ctx.thread_id]


def _read_chats(channels: Channels) -> BaseTool:
    async def read_chats(
            runtime: Runtime,
            name: Annotated[str, Field(description="one chat, to read its last answer; leave out for the list")] = "",
            about: Annotated[str, Field(description=(
                "for the list: only chats with these words in their title or in what was said, two at most"))] = "",
    ) -> Shown:
        """The chats the person had, the last used first, or what came of one of them. For "what did I ask about the
        stalls last week?", and before you change several of them."""
        ctx = current(runtime)
        try:
            talks = await _talks(ctx, channels, about)
            if name:
                talk = one_of(name, talks, fix="Call it without a name to see them")
                there, final = await channels.at_work().answer(ctx.principal, talk)
                return view_of(ctx, held_answer(ctx, talk, there, final, source="read_chats"))
        except KeystoneError as exc:
            return refused(f"Not read: {exc.advice}")
        rows = [{"name": t.title, "agent": t.agent, "last_used": moment(t.chat.updated_at, "datetime", ctx.display),
                 "stands": STANDS[t.state], **({"pinned": True} if t.chat.pinned else {}),
                 **({"put_away": True} if t.chat.archived else {})} for t in talks[:MOST_LISTED]]
        return view_of(ctx, hold(ctx, {"chats": rows, "in_all": len(talks)}, lists={}, source="read_chats"))

    return own_tool(read_chats, holds=True, polled=True)


def _change_chats(channels: Channels) -> BaseTool:
    async def change_chats(
            changes: Annotated[list[Wanted], Field(min_length=1, description="all that the person wants changed")],
            runtime: Runtime,
    ) -> Shown:
        """Rename, pin, put away, bring back, stop or delete chats of the person, when they ask for it. They are asked
        before something is deleted; you need not ask them."""
        ctx = current(runtime)
        threads, person = channels.at_work(), ctx.principal
        try:
            if opened_by_agent(ctx):
                raise ChannelError("this chat was opened by an agent: it can't change others", fix="do the work here")
            talks = await _talks(ctx, channels)
            steps = [(one, one_of(one.name, talks, fix="Look with read_chats")) for one in changes]
            titles = [_title(one) for one, _ in steps]
            keeps = ""  # asked first: the tool begins anew with the answer, and finds chats by the names they had
            if gone := [talk for one, talk in steps if one.change == "delete"]:
                asks = " ".join(ctx.display.say(TO_DELETE, name=talk.title) for talk in gone)
                yes, answer = agreed(ctx, asks, YES_SAID, NO_SAID, themselves=True)
                keeps = "" if yes else f"Nothing was deleted. {without_yes(answer, NO_SAID)}"
                if keeps and len(gone) == len(steps):
                    return refused(keeps)
            done = []
            for (one, talk), title in zip(steps, titles, strict=True):
                if one.change == "delete":
                    if not keeps:
                        await threads.delete(person, talk)
                        done.append(f"“{talk.title}” is deleted.")
                elif one.change == "stop":
                    await threads.stop(talk)
                    done.append(f"“{talk.title}” {'is stopped' if talk.going else 'had ended already'}.")
                else:
                    sets, said = SETS.get(one.change, ({"title": title}, f"is called “{title}” now"))
                    await threads.set(talk, **sets)
                    done.append(f"“{talk.title}” {said}.")
        except KeystoneError as exc:
            return refused(f"Not done: {exc.advice}")
        return " ".join([*done, keeps]).strip(), {}

    return own_tool(change_chats, holds=True, needs_person=True, does="changes")


def _title(one: Wanted) -> str:
    title = shortened(" ".join(one.title.split()), LONGEST_TITLE)
    if one.change == "rename" and not title:
        raise ChannelError(f"say in `title` what “{one.name}” is to be called")
    return title
