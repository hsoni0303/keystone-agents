"""Feature switches. Every optional behaviour can be turned off for the app and per agent; a feature that is off
does not import its extras. Checked answers are not a feature: an agent's `guarantees:` block names what it may
relax, and G10–G15 cannot be switched off."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from keystone.core.strict import Strict


class Features(Strict):

    planning: bool = Field(default=True, description="plans of an orchestrator")
    router: bool = Field(default=True, description="the fast way to one member")
    steering: bool = Field(default=True, description="messages while it works")
    together: bool = Field(default=True, description="members asked again, their notes to each other, and the board")
    workflow: bool = Field(default=True, description="the same work for each of many things, in phases")
    research: bool = Field(default=True, description="a question looked into over several rounds")
    offload: bool = Field(default=True, description="large results set aside")
    clear_old_results: bool = Field(default=True, description="old results cleared from a full prompt")
    memory: bool = Field(default=True, description="memory")
    rag: bool = Field(default=True, description="search in collections of documents")
    artifacts: bool = Field(default=True, description="files agents make")
    sandbox: bool = Field(default=True, description="code in a sandbox")
    browser: bool = Field(default=True, description="the browser of an agent's computer")
    terminal: bool = Field(default=True, description="the terminal of an agent's computer")
    screen: bool = Field(default=True, description="mouse and keyboard on the whole screen of an agent's computer")
    approvals: bool = Field(default=True, description="asking before an action")
    requests: bool = Field(default=True, description="requests a person sends and another approves")
    mail: bool = Field(default=True, description="mail")
    calendar: bool = Field(default=True, description="calendar")
    voice: bool = Field(default=True, description="hearing what people say, and reading answers aloud")
    calls: bool = Field(default=True, description="live calls: talking with the agents, and interrupting them")
    a2a: bool = Field(default=True, description="agents elsewhere")
    standing: bool = Field(default=True, description="agents that watch or run on a schedule")
    channels: bool = Field(default=True, description="channels, and chats an agent opens for a piece of work")
    own_agents: bool = Field(default=True, description="agents that people make for themselves")
    binders: bool = Field(default=True, description="binders: what a person keeps together for some of their chats")
    shares: bool = Field(default=True, description="chats shared to be read, with a link")
    notes: bool = Field(default=True, description="short texts a person keeps")
    skills: bool = Field(default=True, description="ways of working that a person writes for their agents")
    preferences: bool = Field(default=True, description="what a person sets for themselves")
    notices: bool = Field(default=True, description="a list of what happened while a person was away")
    brief: bool = Field(default=True, description="a short message each morning for who wants one")
    todos: bool = Field(default=True, description="a to-do list that a person shares with their agents")
    feedback: bool = Field(default=True, description="thumbs, notes and problem reports on answers")
    judges: bool = Field(default=True, description="models that grade a share of the answers")
    chat_apps: bool = Field(default=True, description="talking to the agents from a chat app")
    folder: bool = Field(default=True, description="a folder of files that all agents of a person share")
    web: bool = Field(default=True, description="web search and pages")
    files: bool = Field(default=True, description="attached files")
    ask_user: bool = Field(default=True, description="asking the person")
    slow_tools: bool = Field(default=True, description="going on while a slow tool works")
    calculate: bool = Field(default=True, description="working a figure out from held ones")
    handoff: bool = Field(default=True, description="a worker passing a question on")
    spending: bool = Field(default=True, description="counting what questions use, and the limits on it")
    advisor: bool = Field(default=True, description="a stronger model an agent asks for advice")
    sources: bool = Field(default=True, description="what is cited from outside is compared with its source")
    rubric: bool = Field(default=True, description="answers graded against criteria before they go out")
    model_queue: bool = Field(default=True, description="one queue for each model server")
    tool_arg_repair: bool = Field(default=True, description="repairing a local model's tool arguments")

    def merged(self, override: Features | dict[str, Any] | None) -> Features:
        """These switches with `override`'s explicitly set ones on top; an app-level `False` stays off."""
        if override is None:
            return self
        over = override if isinstance(override, Features) else Features.model_validate(override)
        explicit = over.model_dump(exclude_unset=True)
        merged = self.model_dump()
        for name, value in explicit.items():
            merged[name] = merged[name] and value
        return Features.model_validate(merged)
