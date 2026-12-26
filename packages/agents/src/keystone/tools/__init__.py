"""keystone.tools: ready tools over the run's held results (figures by reference, lists by id), tool metadata and the
registry that lets specs name tools. Every tool is a plain LangChain `BaseTool`."""

from keystone.core.holding import hold, list_infos, refused, view_of
from keystone.core.tooling import ToolMeta, call_key, meta_of, with_meta
from keystone.tools import arithmetic, attachments, knowledge, masters, people, period, screen, tables, web
from keystone.tools.attachments import FILE_TOOLS, SHELVES, FileShelf, attached_files, file_problems
from keystone.tools.config import WebConfig, WebSearchConfig
from keystone.tools.expressions import Evaluator, ExpressionError, Quantity
from keystone.tools.guard import ToolGuard
from keystone.tools.holding import ResultCapture
from keystone.tools.measures import is_measure
from keystone.tools.meta import (
    ADD_TODO,
    BRIEF_TOOLS,
    CALENDAR_EVENTS,
    CALENDAR_TOOLS,
    CHANGE_AGENT,
    CHANGE_CHATS,
    CHANGE_TODO,
    CHANGE_WORK,
    CHANNEL_TOOLS,
    DRAFT_EVENT,
    DRAFT_MAIL,
    DRAFT_TOOLS,
    FOLDER_TOOLS,
    FOLLOW_UP,
    FREE_TIMES,
    KEEP_SKILL,
    MAIL_TOOLS,
    MAKE_AGENT,
    MESSAGE_AGENT,
    MORNING_BRIEF,
    NOTE_TOOLS,
    OPEN_CHANNEL,
    OPEN_THREAD,
    OWN_AGENT_TOOLS,
    PROPOSE_STANDING,
    READ_MAIL,
    READ_NOTES,
    REPORT_TODO,
    SEARCH_MAIL,
    SKILL,
    SKILL_TOOLS,
    STANDING_TOOLS,
    TODO_TOOLS,
    TODOS,
    TOOLS,
    WATCH_MAIL,
    WORK_STATUS,
    ToolFactory,
    build_tools,
    register_tool,
    tool,
)
from keystone.tools.pages import PageReader
from keystone.tools.requests import REQUEST_TOOLS, draft_request_tool, drafted_requests
from keystone.tools.search import SEARCH_PROVIDERS, SearchHit, SearchQuery, WebSearch
from keystone.tools.web import WEB_TOOLS, web_problems


def _register_context_tools() -> None:
    from keystone.context.offload import read_back_tool
    from keystone.context.recall import recall_tool

    for name, factory in (("read_back", read_back_tool), ("recall", recall_tool)):
        if name not in TOOLS:
            TOOLS.register(name, lambda f=factory, **kw: with_meta(f(**kw), kind="keystone"))


_register_context_tools()

__all__ = [
    "ADD_TODO",
    "BRIEF_TOOLS",
    "CALENDAR_EVENTS",
    "CALENDAR_TOOLS",
    "CHANGE_AGENT",
    "CHANGE_CHATS",
    "CHANGE_TODO",
    "CHANGE_WORK",
    "CHANNEL_TOOLS",
    "DRAFT_EVENT",
    "DRAFT_MAIL",
    "DRAFT_TOOLS",
    "FILE_TOOLS",
    "FOLDER_TOOLS",
    "FOLLOW_UP",
    "FREE_TIMES",
    "KEEP_SKILL",
    "MAIL_TOOLS",
    "MAKE_AGENT",
    "MESSAGE_AGENT",
    "MORNING_BRIEF",
    "NOTE_TOOLS",
    "OPEN_CHANNEL",
    "OPEN_THREAD",
    "OWN_AGENT_TOOLS",
    "PROPOSE_STANDING",
    "READ_MAIL",
    "READ_NOTES",
    "REPORT_TODO",
    "REQUEST_TOOLS",
    "SEARCH_MAIL",
    "SEARCH_PROVIDERS",
    "SHELVES",
    "SKILL",
    "SKILL_TOOLS",
    "STANDING_TOOLS",
    "TODOS",
    "TODO_TOOLS",
    "TOOLS",
    "WATCH_MAIL",
    "WEB_TOOLS",
    "WORK_STATUS",
    "Evaluator",
    "ExpressionError",
    "FileShelf",
    "PageReader",
    "Quantity",
    "ResultCapture",
    "SearchHit",
    "SearchQuery",
    "ToolFactory",
    "ToolGuard",
    "ToolMeta",
    "WebConfig",
    "WebSearch",
    "WebSearchConfig",
    "arithmetic",
    "attached_files",
    "attachments",
    "build_tools",
    "call_key",
    "draft_request_tool",
    "drafted_requests",
    "file_problems",
    "hold",
    "is_measure",
    "knowledge",
    "list_infos",
    "masters",
    "meta_of",
    "people",
    "period",
    "refused",
    "register_tool",
    "screen",
    "tables",
    "tool",
    "view_of",
    "web",
    "web_problems",
    "with_meta",
]
