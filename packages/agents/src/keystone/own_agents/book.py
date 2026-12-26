"""The agents a person made. One agent of the project stands for them all: a run in a chat of theirs is that agent's,
with their words beside the question and without the tools they were not given."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any, get_args

from keystone.agents.unattended import NOTHING_TO_TELL, Unattended
from keystone.channels.rules import Worker, lasting_chat
from keystone.core.check import OWN
from keystone.core.depth import depth_named
from keystone.core.errors import KeystoneError, Problem, existing, setting_problem
from keystone.core.hashing import new_id
from keystone.core.principal import Principal, thread_key
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.specparts import FileTool
from keystone.core.specs import AgentSpec, OrchestratorSpec
from keystone.core.standing import StandingAgent
from keystone.core.state import ENTRY, REMOVED, SPEAKS_AS, WITHHELD, add_own_words
from keystone.core.strict import Strict
from keystone.documents import Attachments
from keystone.own_agents.config import OwnAgentsConfig
from keystone.own_agents.messages import (
    ASSISTANT,
    IN_GROUP,
    MESSAGE,
    MUST_ANSWER,
    OR_SILENT,
    AgentMessage,
    Back,
    Post,
    Reached,
    in_chat,
    message_told,
    message_tool,
)
from keystone.own_agents.tool import own_agent_tools
from keystone.standing.trying import INSTEAD_OF, Tried, tried_once
from keystone.storage import LastingOwnAgents, OwnAgent, OwnAgentsHere, OwnAgentStore
from keystone.storage.shared import StoreInUse
from keystone.tools import MESSAGE_AGENT, OPEN_THREAD, OWN_AGENT_TOOLS, SHELVES, FileShelf

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.agents.build import Builder
    from keystone.standing import Standing

LONGEST = {"name": 80, "label": 40, "does": 300, "look": 80}
THIS = "own_agent"
"""The service with the agent whose chat a run is in."""
THEIRS = "their_own_agents"
"""The service with all of the person's, for an agent that gives them work."""
TEAM = "team"
"""What a person gives when theirs may have the project's agent hand work to its members."""
FILES = "files"
"""What a person gives when theirs may use the file tools (`filesystem:`)."""
FILE_TOOLS = frozenset(get_args(FileTool))
TEAM_TOOLS = frozenset({"delegate", "make_plan", "run_plan", "manage_work", "ask_again", "run_phases"})
ALWAYS = frozenset({"read_back", "define", "ask_user", "calculate", "recall", "wait_for_results", "ask_advisor",
                    "hand_over", "read_attachment"})
"""Tools that only help with an answer: every one has them."""
HANDS_ON = "hand_on"
"""Never theirs: the other agent has all of its tools in the same chat."""
HELPERS = "task"
"""Deep Agents' tool for sub-agents (`subagents:`)."""
GROUP = "own_agents_group"
"""The service with the members of the group chat a run is in."""
MOST_IN_GROUP = 6
TRIES = "Its person tries it out before they make it."


class OwnAgentError(KeystoneError):
    code = "own_agent.refused"


class GoneError(OwnAgentError):
    code = "own_agent.gone"


class OwnDraft(Strict):
    """What a person says of an agent of theirs."""

    name: str
    does: str
    label: str = ""
    instructions: str = ""
    tools: list[str] = []
    depth: str | None = None
    look: str = ""
    members: list[str] = []
    """A group chat of these others, by their ids. It has no tools and no jobs of its own."""


class OwnAgents:
    def __init__(self, keystone: Keystone, config: OwnAgentsConfig | Mapping[str, Any] | None = None, *,
                 store: OwnAgentStore | None = None) -> None:
        """`config`: the project's `own_agents:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(OwnAgentsConfig, "own_agents", keystone.project, config)
        self.entry = _entry(keystone, self.config)
        self.store: StoreInUse[OwnAgentStore] = StoreInUse(keystone, store, OwnAgentsHere, LastingOwnAgents)
        chats = keystone.attachments
        self.files = Attachments(
            chats.config.model_copy(update={"dir": self.config.dir, "max_files": self.config.max_files,
                                            "keep_days": None}),
            keystone.builder.root, chats.see, holder="agent", prefix="own")
        self._listing = False
        self.post: Post | None = None
        """Who brings what agents write to each other: the server."""
        keystone.services["own_agents"] = self
        if not self:
            return
        self._place = keystone.memory.place_of
        keystone.memory.place_of = self._remembered_in
        keystone.depth_of = self._depth
        keystone.on_forget.append(self._chat_deleted)
        keystone.on_run.append(self._note)
        keystone.builder.notes += [message_told, _told, self._team_told, self._asked_by_name]
        keystone.builder.extra_tools.append(self._tools)
        keystone.builder.forget()

    def __bool__(self) -> bool:
        return self.keystone.features.own_agents and self.given and self.entry in self.keystone.agents

    @property
    def standing(self) -> Standing | None:
        found: Standing | None = self.keystone.services.get("standing")
        return found if self.keystone.features.standing else None

    @staticmethod
    def key(person: Principal, id: str) -> str:
        return thread_key(person, f"own-{id}")

    def _tools(self, spec: AgentSpec, builder: Builder) -> list[Any]:
        asked = OWN_AGENT_TOOLS & set(spec.tool_names())
        return [] if self._listing or not asked else [
            t for t in (*own_agent_tools(self), message_tool(self)) if t.name in asked]

    def choices(self) -> dict[str, str]:
        """The tools a person can give to one of theirs, each with what it is for."""
        self._listing = True  # the tools that make an agent list these
        try:
            return _choices(self.keystone, self.keystone.agents[self.entry])
        finally:
            self._listing = False

    # what people do

    async def all(self, person: Principal) -> list[OwnAgent]:
        return await (await self.store()).all(person.hashed_id())

    async def get(self, person: Principal, id: str) -> OwnAgent:
        return existing(await (await self.store()).get(person.hashed_id(), id), f"agent '{id}'")

    async def named(self, person: Principal, name: str) -> OwnAgent:
        wanted, there = " ".join(name.split()).casefold(), await self.all(person)
        found = next((a for a in there if a.name.casefold() == wanted), None)
        if found is None:
            raise OwnAgentError(f"the person made no agent '{name}'",
                                fix=f"theirs are: {', '.join(a.name for a in there) or 'none yet'}")
        return found

    async def checked(self, person: Principal, draft: OwnDraft) -> OwnAgent:
        """The agent as it would be made; refused when it can't be. Nothing is kept."""
        await self.keystone.prepare()  # its tools may stand on a server that was not asked yet
        there = await self.all(person)
        if len(there) >= self.config.most:
            raise OwnAgentError(f"there are {self.config.most} agents already", fix="delete one first")
        made = OwnAgent(id=new_id(), owner=person.hashed_id(), **self._words(draft.model_dump()))
        self._free(made.name, there)
        self._members(made.members, there)
        return made

    async def make(self, person: Principal, draft: OwnDraft, jobs: Sequence[Mapping[str, Any]] = ()) -> OwnAgent:
        """A new one, with what it does by itself. All of it is there afterwards, or nothing."""
        made = await self.checked(person, draft)
        for job in jobs:
            await self.check_job(person, job)
        if not await (await self.store()).keep(made, most=self.config.most):
            raise OwnAgentError(f"there are {self.config.most} agents already", fix="delete one first")
        try:
            for job in jobs:
                await self.add_job(person, made.id, job)
        except BaseException:
            await self.delete(person, made.id)
            raise
        return made

    async def change(self, person: Principal, id: str, changes: Mapping[str, Any]) -> OwnAgent:
        """The next question in each of its chats finds it so."""
        kept = await self.checked_change(person, id, changes)
        return existing(await (await self.store()).change(person.hashed_id(), id, lambda a: a.model_copy(
            update=kept | {"updated_at": utcnow()})), f"agent '{id}'")

    async def checked_change(self, person: Principal, id: str, changes: Mapping[str, Any]) -> dict[str, Any]:
        """The changes as they would be kept; refused when they can't be."""
        await self.get(person, id)
        kept = self._words(changes)
        others = [a for a in await self.all(person) if a.id != id]
        if "name" in kept:
            self._free(kept["name"], others)
        self._members(kept.get("members") or [], others)
        return kept

    async def delete(self, person: Principal, id: str) -> None:
        """With its jobs, its files and what it remembered. Its chats stay to be read."""
        await self.get(person, id)
        for job in await self.jobs(person, id):
            await self._works().remove(person, job.id)
        await (await self.store()).delete(person.hashed_id(), id)
        await asyncio.to_thread(self.files.folders.drop, self.key(person, id))
        memory = self.keystone.memory
        if memory and memory.knows(person):
            await memory.within(_place(id)).clear(person)

    @staticmethod
    def _members(ids: Sequence[str], there: Sequence[OwnAgent]) -> None:
        if ids and (not 1 < len(set(ids)) <= MOST_IN_GROUP or
                    not set(ids) <= {a.id for a in there if not a.members}):
            raise OwnAgentError("a group has two to six of the person's agents")

    def _words(self, said: Mapping[str, Any]) -> dict[str, Any]:
        """What was said, as it is kept."""
        kept = dict(said)
        for field in ("name", "label", "does", "instructions", "look"):
            if field not in kept:
                continue
            text = str(kept[field]).strip()
            kept[field] = text if field == "instructions" else " ".join(text.split())
            most = LONGEST.get(field, self.config.instructions_chars)
            if len(kept[field]) > most:
                raise OwnAgentError(f"its {field} may have {most:,} characters")
            if field in ("name", "does") and not kept[field]:
                raise OwnAgentError(f"it needs a {field}" if field == "name" else "say in `does` what it is for")
        if "tools" in kept:
            there = self.choices()
            if unknown := [t for t in kept["tools"] if t not in there]:
                raise OwnAgentError(f"there is no tool '{unknown[0]}' to give it",
                                    fix=f"use some of: {', '.join(there)}")
            kept["tools"] = list(dict.fromkeys(kept["tools"]))
        if kept.get("depth") is not None:
            depth_named(self.keystone.builder.depths, kept["depth"])
        return kept

    def _free(self, name: str, there: Sequence[OwnAgent]) -> None:
        ours = {n.casefold() for a in self.keystone.agents for n in (a, self.keystone.label(a))}
        if name.casefold() in ours | {a.name.casefold() for a in there}:
            raise OwnAgentError(f"there is an agent '{name}' already", fix="choose another name, or change that one")

    # what it does by itself

    def _works(self) -> Standing:
        if self.standing is None:
            raise OwnAgentError("agents can't work by themselves here", fix="make it without a job")
        return self.standing

    async def jobs(self, person: Principal, *ids: str) -> list[StandingAgent]:
        """The standing agents that belong to these, or to any."""
        if self.standing is None:
            return []
        every = await self.standing.every(person)
        whose = await self.whose(person, [job.chat for job in every])
        return [job for job in every if whose.get(job.chat) is not None and (not ids or whose[job.chat] in ids)]

    async def whose(self, person: Principal, chats: Sequence[str]) -> dict[str, str]:
        """Which agent of theirs each of these chats belongs to, as the person's app names them."""
        keys = {thread_key(person, chat): chat for chat in chats}
        return {keys[thread]: agent for thread, agent in (await (await self.store()).of(list(keys))).items()}

    async def check_job(self, person: Principal, job: Mapping[str, Any], *, new: bool = True) -> StandingAgent:
        """The job as it would begin; refused when it can't work. `new`: one more than there are."""
        return await self._works().check(person, {**job, "entry": self.entry}, new=new)

    async def set_job(self, person: Principal, id: str, job: Mapping[str, Any]) -> StandingAgent:
        """In place of the one it has of that kind (what it follows, or set times); else one more."""
        kind = job["trigger"]["kind"]
        before = next((j for j in await self.jobs(person, id) if j.kind == kind), None)
        if before is None:
            return await self.add_job(person, id, job)
        return await self._works().edit(person, before.id, {k: job[k] for k in ("goal", "trigger", "tell")})

    async def add_job(self, person: Principal, id: str, job: Mapping[str, Any]) -> StandingAgent:
        await self.get(person, id)
        made = await self._works().create(person, {**job, "entry": self.entry})
        await self.belongs(person, made.chat, id)
        return made

    async def belongs(self, person: Principal, chat: str, id: str) -> None:
        """A chat is this agent's from its next question on, for good."""
        if await (await self.store()).put(thread_key(person, chat), id) != id:
            raise OwnAgentError("this chat belongs to another agent", fix="start a new chat")

    async def proposed(self, job: StandingAgent, asked_in: str, person: Principal) -> None:
        """What one of theirs proposes in its chat is its own job."""
        await self.follow(thread_key(person, job.chat), asked_in)

    async def follow(self, thread: str, opened_from: str) -> None:
        """A chat that is opened from one of theirs belongs to the same: with all of the project's agent's tools, it
        could do there what it may not do here."""
        store = await self.store()
        if (id := (await store.of([opened_from])).get(opened_from)) is not None:
            await store.put(thread, id)

    async def try_out(self, person: Principal, draft: OwnDraft, question: str) -> Tried:
        """A draft answers once. Nothing is kept, and what it would change or send is only noted."""
        made = OwnAgent(id=new_id(), owner=person.hashed_id(), **self._words(draft.model_dump()))
        run = Unattended(since=utcnow(), why=TRIES, tries=True, there=True, asks=True, drafts=True)
        return await tried_once(self.keystone, person, question, self.entry, run, {THIS: made})

    # the project's own team

    async def workers(self, person: Principal) -> list[Worker]:
        """Theirs, for an agent that directs its person's own."""
        async def begins(id: str, thread: str) -> None:
            store = await self.store()
            await store.forget(thread)
            await store.put(thread, id)

        return [Worker(a.name, self.entry, a.depth, partial(begins, a.id)) for a in await self.all(person)]

    def team(self) -> dict[str, list[str]]:
        """The project's agents that others give work to, each with those others."""
        found: dict[str, list[str]] = {}
        for spec in self.keystone.agents.values():
            for name in _gives_work_to(spec):
                if name in self.keystone.agents:
                    found.setdefault(name, []).append(spec.name)
        return found

    async def removed(self, person: Principal) -> set[str]:
        """Those of them that the person does without."""
        return await (await self.store()).removed(person.hashed_id()) if self.config.team else set()

    async def remove(self, person: Principal, name: str, *, back: bool = False) -> None:
        existing(self.team().get(name), f"agent '{name}' in a team")
        await (await self.store()).remove(person.hashed_id(), name, back=back)

    # what they write to each other

    def at_work(self) -> Post:
        if self.post is None:
            raise OwnAgentError("agents write to each other on a server only", fix="do it here")
        return self.post

    @property
    def assistant(self) -> str | None:
        return next((n for n in self.keystone.entry if self.keystone.agents[n].role == "assistant"), None)

    async def reached(self, ctx: RunContext, to: str) -> Reached:
        """Whom a name stands for; never the one that writes, nor its own group."""
        wanted, me = " ".join(to.split()).strip("“”\"").casefold(), await self._of(ctx)
        there = [Reached(a.name, self.entry, home_of(a.id), a.id) for a in await self.all(ctx.principal)
                 if me is None or (a.id != me.id and me.id not in a.members)]
        if self.assistant is not None and (me is not None or ctx.service(ENTRY) != self.assistant):
            there.append(Reached(self.keystone.label(self.assistant), self.assistant, self.assistant))
        found = next((r for r in there if r.name.casefold() == wanted or (r.own is None and wanted == ASSISTANT)), None)
        if found is None or ctx.incognito:
            raise OwnAgentError(f"there is no agent '{to}' to write to from here", fix=(
                f"use one of: {', '.join(r.name if r.own else ASSISTANT for r in there) or 'nobody yet'}"))
        return found

    async def speaker(self, ctx: RunContext) -> str:
        me = await self._of(ctx)
        return me.name if me is not None else self.keystone.label(str(ctx.service(ENTRY)))

    async def answers_to(self, ctx: RunContext) -> Back:
        """This chat; for one that works on a job by itself its lasting one, where its person finds it."""
        me = await self._of(ctx)
        chat = lasting_chat(home_of(me.id)) if me is not None and ctx.alone else in_chat(ctx)
        return Back(thread_id=chat, title=await self.speaker(ctx), agent=str(ctx.service(ENTRY)), alone=ctx.alone)

    async def speak(self, person: Principal, chat: str, question: str) -> list[str]:
        """Who answers a question in a group chat, in their order: those it names, else all. Empty in any other."""
        there = await self.all(person)
        id = (await self.whose(person, [chat])).get(chat)
        group = next((a for a in there if a.id == id), None)
        members = [a for m in (group.members if group else []) for a in there if a.id == m]
        return [a.id for a in members if _says(question.casefold(), a.name.casefold())] or [a.id for a in members]

    # what runs find

    async def _of(self, ctx: RunContext) -> OwnAgent | None:
        """Whose chat a run is in, looked up once a run. A chat that another agent of the project answers in now is
        that agent's work."""
        if THIS not in ctx.services:
            ctx.services[THIS] = None
            chat = ctx.service(INSTEAD_OF) or ctx.thread_id
            store = await self.store()
            id = (await store.of([chat])).get(chat) if chat and ctx.service(ENTRY) in (None, self.entry) else None
            if id is not None and (found := await store.get(ctx.principal.hashed_id(), id)) is None:
                raise GoneError("the agent of this chat was deleted", fix="start a new chat")
            if id is not None and found is not None and found.members:
                found = await self._speaking(ctx, found)
            ctx.services[THIS] = found if id is not None else None
        there: OwnAgent | None = ctx.services[THIS]
        return there

    async def _speaking(self, ctx: RunContext, group: OwnAgent) -> OwnAgent:
        """The member of a group whose turn it is."""
        message: AgentMessage | None = ctx.service(MESSAGE)
        turn = message.turn if message is not None else []  # the server says whose it is
        there = {a.id: a for a in await self.all(ctx.principal)}
        if not turn or turn[0] not in there:
            raise GoneError("nobody is left in this group", fix="add an agent to it, or delete it")
        speaks = there[turn[0]]
        ctx.services |= {SPEAKS_AS: speaks.name, GROUP: [there[m] for m in group.members if m in there]}
        return speaks

    async def _depth(self, ctx: RunContext) -> str | None:
        found = await self._of(ctx)
        return found.depth if found is not None and found.depth in self.keystone.builder.depths else None

    async def _remembered_in(self, ctx: RunContext) -> str:
        found = await self._of(ctx)
        return _place(found.id) if found is not None else await self._place(ctx)

    async def _note(self, ctx: RunContext) -> None:
        entry = str(ctx.service(ENTRY))
        if entry != self.entry:
            ctx.services[THIS] = None
        ctx.services[REMOVED] = gone = await self.removed(ctx.principal)
        if (made := await self._of(ctx)) is None:
            if entry in gone:
                raise OwnAgentError(f"you removed {self.keystone.label(entry)} from your team",
                                    fix="bring it back first")
            if {OWN, MESSAGE_AGENT} & {*self.keystone.agents[entry].directs, *self.keystone.agents[entry].tool_names()}:
                ctx.services[THEIRS] = await self.all(ctx.principal)
            return
        ctx.services[THEIRS] = [a for a in await self.all(ctx.principal) if a.id != made.id]
        without = set(self.choices()) - set(made.tools)
        for name, tools in ((TEAM, TEAM_TOOLS), (FILES, FILE_TOOLS)):
            without |= tools if name in without else set()
        # in a group they hear each other anyway
        without |= OWN_AGENT_TOOLS - (set() if ctx.service(GROUP) else {MESSAGE_AGENT})
        ctx.services[WITHHELD] = {*(ctx.service(WITHHELD) or ()), *without, HANDS_ON}
        add_own_words(ctx, made.instructions, made.does, made.name)
        ctx.services[SHELVES] = [*(ctx.service(SHELVES) or []), FileShelf(
            self.files, self.key(ctx.principal, made.id), f"given to “{made.name}” by the person, for all its chats")]

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).forget(thread)

    def _team_told(self, ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        """Whom the agent can't give work to any more, and whom the person made."""
        spec = self.keystone.agents.get(ctx.frame.agent)
        if ctx.frame.depth or spec is None:
            return None
        gone = [self.keystone.label(n) for n in _gives_work_to(spec) if n in (ctx.service(REMOVED) or ())]
        said = [f"The person removed these from their team: {', '.join(gone)}. Give them no work, and don't offer "
                "it."] if gone else []
        if made := ctx.service(THEIRS):
            for_ = [t for t in (OPEN_THREAD, MESSAGE_AGENT) if t in spec.tool_names()]
            said += [f"Agents that the person has, for {' and '.join(for_)}:",
                     *(f"- {a.name}: {a.does}" for a in made)]
        return "\n".join(said) or None

    def _asked_by_name(self, ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        """A person who names an agent wants that one: a model does small things itself all the same."""
        spec = self.keystone.agents.get(ctx.frame.agent)
        if ctx.frame.depth or spec is None or ctx.alone:
            return None
        gone = ctx.service(REMOVED) or ()
        labels = [self.keystone.label(n) for n in _gives_work_to(spec) if n in self.keystone.agents and n not in gone]
        # one called by a plain small word, as "research", can't be told from the word
        said = [n for n in labels if n != n.lower() and _says(question, n)]
        said += [a.name for a in ctx.service(THEIRS) or [] if _says(question.casefold(), a.name.casefold())]
        return None if not said else (f"The person names {' and '.join(said)}, an agent you can give work to. If they "
                                      "want it to do this, have it done there, however small it is, and not by you.")


OWN_PLACE = "own-"


def home_of(id: str) -> str:
    """The one chat of an agent that stays, where others write to it (its first id: `lasting_chat`)."""
    return f"bot-{id}"


def _place(id: str) -> str:
    return f"{OWN_PLACE}{id}"


def _gives_work_to(spec: AgentSpec) -> list[str]:
    members = [m.name for m in spec.member_refs()] if isinstance(spec, OrchestratorSpec) else []
    return [n for n in dict.fromkeys([*spec.directs, *members]) if n != OWN]


def _says(text: str, name: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) is not None


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?])\s", " ".join(text.split()), maxsplit=1)[0]


def _told(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the question in a chat of one that a person made (a context provider)."""
    made: OwnAgent | None = ctx.service(THIS)
    if made is None or ctx.frame.depth:
        return None
    said = f"Here you are “{made.name}”, one of this person's lasting teammates. Your job, in their words: {made.does}"
    if made.instructions:
        said += ("\nHow they want it to work, in their words. It says how, and what to do when they ask for that work; "
                 "what they ask now comes first, however small. It allows nothing that needs their yes:\n"
                 f"{made.instructions}")
    said += ("\nThis is kept already: note none of it down. What you write for somebody else holds only what you were "
             "told or found; what you don't know, leave out, and invent no details.")
    if group := ctx.service(GROUP):
        said += "\n" + IN_GROUP.format(who=", ".join(f"{a.name} ({a.does})" for a in group), name=made.name)
        message: AgentMessage | None = ctx.service(MESSAGE)
        last = message is not None and not message.by and len(message.turn) == 1
        said += MUST_ANSWER if last else OR_SILENT.format(token=NOTHING_TO_TELL)
    return said


def _choices(keystone: Keystone, spec: AgentSpec) -> dict[str, str]:
    builder = keystone.builder
    tools = builder.tools_for(spec)
    always = set(ALWAYS)
    if builder.memory:
        always |= {t.name for t in builder.memory.tools(builder.remembers(spec.name), can_ask=True)}
    found = {t.name: _first_sentence(t.description) for t in tools
             if t.name not in always | TEAM_TOOLS | OWN_AGENT_TOOLS}
    if isinstance(spec, OrchestratorSpec) and (members := [m.name for m in spec.member_refs()]):
        does = {keystone.label(m): _first_sentence(keystone.agents[m].description).rstrip(".") for m in members}
        found[TEAM] = f"Give work to others: {'; '.join(f'{name} ({what})' for name, what in does.items())}."
    if spec.filesystem is not None:
        found[FILES] = "Keep working files: read, write and change them."
    return found | ({HELPERS: "Give parts of the work to helpers."} if spec.subagents else {})


def own_agent_problems(keystone: Keystone) -> list[Problem]:
    """What is wrong with a project's `own_agents:`."""
    if keystone.project is None or "own_agents" not in keystone.project.sections or not keystone.features.own_agents:
        return []
    config, _ = settings_of(OwnAgentsConfig, "own_agents", keystone.project)
    entry = _entry(keystone, config)
    if entry not in keystone.agents:
        return [setting_problem("own_agents.entry", f"'{entry}' is no agent here",
                                f"name one of: {', '.join(sorted(keystone.agents))}")]
    spec, depths = keystone.agents[entry], keystone.builder.depths
    # a server's tools are listed when the first question comes; until then they are those the project names
    served, spec = spec.mcp, spec.model_copy(update={"mcp": None})
    there = {*(_choices(keystone, spec) if config.ready else ()), *(served.tools or () if served else ())}
    unsure = served is not None and served.tools is None
    return [
        *(setting_problem(f"own_agents.ready.{one.name}", f"{entry} has no tool '{tool}' to give it",
                          f"use some of: {', '.join(sorted(there))}")
          for one in config.ready for tool in one.tools if tool not in there and not unsure),
        *(setting_problem(f"own_agents.ready.{one.name}", f"there is no depth '{one.depth}'",
                          f"use one of: {', '.join(depths) or 'none are set'}")
          for one in config.ready if one.depth is not None and one.depth not in depths)]


def _entry(keystone: Keystone, config: OwnAgentsConfig) -> str:
    return config.entry or next(iter([*keystone.entry, *keystone.agents]), "")
