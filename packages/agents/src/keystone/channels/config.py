"""The `channels:` section of keystone.yaml."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from keystone.core.ruling import May
from keystone.core.strict import Strict


class ChannelsConfig(Strict):

    open_threads: May = Field(default="allow", description=(
        "whether an agent with the tool `open_thread` may start work in a chat of its own: by itself, after the "
        "person's yes, or not"))
    open_channels: May = Field(default="ask", description="the same for new channels, with the tool `open_channel`")
    threads_per_question: int = Field(default=5, ge=1, description="chats one question may open")
    tell_when_done: bool = Field(default=False, description=(
        "the person is told when work that an agent gave away has ended: a standing agent that code sets up reads the "
        "result and says what came of it. The agent that gives work away needs the tool `work_status`"))
    long_work: Literal["here", "send_on"] = Field(default="here", description=(
        "`send_on`: an agent with `role: assistant` and the tool `open_thread` gives longer work a chat of its own. "
        "The first tools it calls for such a question are not run, nor those that take long by nature, and it is "
        "told to open one. What asks for longer work in other languages than English stands in the pack's words.yaml"))
    most: int = Field(default=50, ge=1, description="open channels a person may have")
