"""The `channels:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.ruling import May
from keystone.core.strict import Strict


class ChannelsConfig(Strict):

    open_threads: May = Field(default="allow", description=(
        "whether an agent with the tool `open_thread` may start work in a chat of its own: by itself, after the "
        "person's yes, or not"))
    open_channels: May = Field(default="ask", description="the same for new channels, with the tool `open_channel`")
    threads_per_question: int = Field(default=5, ge=1, description="chats one question may open")
    most: int = Field(default=50, ge=1, description="open channels a person may have")
