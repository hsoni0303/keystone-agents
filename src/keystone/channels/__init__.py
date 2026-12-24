"""Channels: topics that keep a person's chats together, and chats that an agent opens for a piece of work."""

from keystone.channels.book import Channels
from keystone.channels.config import ChannelsConfig
from keystone.channels.rules import ChannelError

__all__ = ["ChannelError", "Channels", "ChannelsConfig"]
