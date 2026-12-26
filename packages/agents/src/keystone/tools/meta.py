"""Tool metadata and the tool registry. Any LangChain tool works; registering one lets specs name it and gives
keystone what it needs to know (is it an action, does it return a whole population, does it need approval)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.tools import BaseTool
from langchain_core.tools import tool as lc_tool

from keystone.core.plugins import Registry, import_object, registry
from keystone.core.tooling import ToolMeta, with_meta

PROPOSE_STANDING = "propose_standing_agent"
STANDING_TOOLS = frozenset({PROPOSE_STANDING})
"""Tools the `standing` feature switch takes away. They are made in `keystone.standing`, and are there once a `Standing`
is (a server always has one)."""

OPEN_THREAD, OPEN_CHANNEL = "open_thread", "open_channel"
WORK_STATUS, CHANGE_WORK, FOLLOW_UP = "work_status", "change_work", "follow_up"
READ_CHATS, CHANGE_CHATS = "read_chats", "change_chats"
CHANNEL_TOOLS = frozenset({OPEN_THREAD, OPEN_CHANNEL, WORK_STATUS, CHANGE_WORK, FOLLOW_UP, READ_CHATS, CHANGE_CHATS})
"""Tools the `channels` feature switch takes away, made in `keystone.channels` as those are."""

ADD_TODO, TODOS, REPORT_TODO, CHANGE_TODO = "add_todo", "todos", "report_todo", "change_todo"
TODO_TOOLS = frozenset({ADD_TODO, TODOS, REPORT_TODO, CHANGE_TODO})
"""Tools the `todos` feature switch takes away, made in `keystone.todos`."""

FOLDER_TOOLS = frozenset({"save_data", "save_text", "change_text", "open_file", "list_files"})
"""Tools the `folder` feature switch takes away, made in `keystone.folder`."""

MAKE_AGENT, CHANGE_AGENT = "make_agent", "change_agent"
MESSAGE_AGENT = "message_agent"
OWN_AGENT_TOOLS = frozenset({MAKE_AGENT, CHANGE_AGENT, MESSAGE_AGENT})
"""Tools the `own_agents` feature switch takes away, made in `keystone.own_agents`."""

MORNING_BRIEF = "morning_brief"
BRIEF_TOOLS = frozenset({MORNING_BRIEF})
"""Tools the `brief` feature switch takes away, made in `keystone.brief`."""

READ_NOTES = "read_notes"
NOTE_TOOLS = frozenset({READ_NOTES})
"""Tools the `notes` feature switch takes away, made in `keystone.notes`."""

SKILL, KEEP_SKILL = "skill", "keep_skill"
SKILL_TOOLS = frozenset({SKILL, KEEP_SKILL})
"""Tools the `skills` feature switch takes away, made in `keystone.skills`."""

SEARCH_MAIL, READ_MAIL, DRAFT_MAIL, WATCH_MAIL = "search_mail", "read_mail", "draft_mail", "watch_mail"
MAIL_TOOLS = frozenset({SEARCH_MAIL, READ_MAIL, DRAFT_MAIL, WATCH_MAIL})
"""Tools the `mail` feature switch takes away, made in `keystone.connectors` as the next ones are."""
CALENDAR_EVENTS, FREE_TIMES, DRAFT_EVENT = "calendar_events", "free_times", "draft_event"
CALENDAR_TOOLS = frozenset({CALENDAR_EVENTS, FREE_TIMES, DRAFT_EVENT})
"""Tools the `calendar` feature switch takes away."""
DRAFT_TOOLS = frozenset({DRAFT_MAIL, DRAFT_EVENT})
"""What they write waits for the person, so with nobody there an agent has them only where it may draft."""


def tool(fn: Callable[..., Any] | None = None, *, name: str | None = None, meta: ToolMeta | None = None,
         **kwargs: Any) -> Any:
    """LangChain's `@tool` with keystone metadata: `@tool(meta=ToolMeta(kind="action", risk="write"))`."""

    def wrap(f: Callable[..., Any]) -> BaseTool:
        made = lc_tool(name, **kwargs)(f) if name else lc_tool(**kwargs)(f) if kwargs else lc_tool(f)
        return with_meta(made, meta)

    return wrap(fn) if fn is not None else wrap


ToolFactory = Callable[..., BaseTool | Sequence[BaseTool]]
TOOLS: Registry[ToolFactory] = registry("tools")


def register_tool(name: str, *, replace: bool = False) -> Callable[[ToolFactory], ToolFactory]:
    """Register a tool factory: called with the tool's settings from a spec (`{web_search: {max_results: 5}}`)."""
    return TOOLS.register(name, replace=replace)


def build_tools(refs: Sequence[Any], defined: dict[str, Any] | None = None) -> list[BaseTool]:
    """Tools from spec references: a registered name, `{name: {settings}}`, a project-defined tool (a `BaseTool`, a
    function, or `{import: pkg.mod:obj, ...meta}`), a `BaseTool`, or a plain function."""
    defined = defined or {}
    out: list[BaseTool] = []
    for ref in refs:
        name, settings = _split(ref)
        if isinstance(ref, BaseTool):
            out.append(ref)
        elif callable(ref) and name is None:
            out.append(tool(ref))
        elif name in defined:
            out.extend(_defined(name, defined[name], settings))
        elif name is not None:
            made = TOOLS.get(name)(**settings)
            out.extend(made if isinstance(made, Sequence) else [made])
    return out


def _split(ref: Any) -> tuple[str | None, dict[str, Any]]:
    if isinstance(ref, str):
        return ref, {}
    if isinstance(ref, dict) and len(ref) == 1:
        name, settings = next(iter(ref.items()))
        return str(name), dict(settings or {})
    return None, {}


def _defined(name: str, entry: Any, settings: dict[str, Any]) -> list[BaseTool]:
    if isinstance(entry, BaseTool):
        return [entry]
    data = {} if callable(entry) else dict(entry)
    target = entry if callable(entry) else import_object(data.pop("import"))
    made = target(**settings) if isinstance(target, type) or (callable(target) and settings) else target
    tools = list(made) if isinstance(made, Sequence) else [made]
    built = [t if isinstance(t, BaseTool) else tool(t) for t in tools]
    if len(built) == 1 and built[0].name != name:
        built[0].name = name
    return [with_meta(t, data) for t in built]
