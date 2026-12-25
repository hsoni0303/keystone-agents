"""A person's skills. Only the person writes one, or says yes to what an agent wrote down for them; an agent is told
which there are and opens the one that fits."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from keystone.context.ranking import BM25, ranked, words
from keystone.core.check import named_by
from keystone.core.errors import KeystoneError, NotFoundError, existing
from keystone.core.hashing import new_id
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.state import add_own_words
from keystone.skills.config import SkillsConfig
from keystone.skills.writing import Draft, drafted
from keystone.storage import LastingSkills, Skill, SkillsHere, SkillStore
from keystone.storage.shared import StoreInUse
from keystone.tools import SKILL, SKILL_TOOLS

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST = {"name": 80, "when": 300}
THERE = "skills"
"""The service with the person's skills that are on."""
READ = "skills_read"
"""The service with the names of those the run opened."""


class SkillError(KeystoneError):
    code = "skill.refused"


class Skills:
    def __init__(self, keystone: Keystone, config: SkillsConfig | Mapping[str, Any] | None = None, *,
                 store: SkillStore | None = None) -> None:
        """`config`: the project's `skills:` section unless given."""
        from keystone.skills.tools import skill_tools

        self.keystone = keystone
        self.config, self.given = settings_of(SkillsConfig, "skills", keystone.project, config)
        self.store: StoreInUse[SkillStore] = StoreInUse(keystone, store, SkillsHere, LastingSkills)
        keystone.services["skills"] = self
        keystone.on_run.append(self._note)
        keystone.builder.notes_of_tools[SKILL] = self._told
        for tool in skill_tools(self):
            keystone.builder.defined_tools.setdefault(tool.name, tool)
        keystone.builder.forget()

    def __bool__(self) -> bool:
        """Whether the project uses skills: it has the section, or an agent has the tool."""
        return self.keystone.features.skills and (self.given or self._followed())

    def _followed(self) -> bool:
        return named_by(SKILL_TOOLS, self.keystone.agents)

    async def all(self, person: Principal) -> list[Skill]:
        return await (await self.store()).all(person.hashed_id())

    async def get(self, person: Principal, id: str) -> Skill:
        return existing(await (await self.store()).get(person.hashed_id(), id), f"skill '{id}'")

    async def add(self, person: Principal, name: str, when: str, text: str) -> Skill:
        made = Skill(id=new_id(), owner=person.hashed_id(),
                     **self.checked(name=name, when=when, text=text))
        await self._free(person, made.name)
        if not await (await self.store()).keep(made, most=self.config.most):
            raise SkillError(f"there are {self.config.most} skills already", fix="delete one first")
        return made

    async def change(self, person: Principal, id: str, *, on: bool | None = None, **changes: str | None) -> Skill:
        """Its `name`, `when` or `text`, or whether it is `on`. The next question reads it so."""
        kept: dict[str, Any] = self.checked(**{k: v for k, v in changes.items() if v is not None})
        if "name" in kept:
            await self._free(person, kept["name"], but=id)
        kept |= {"updated_at": utcnow()} | ({} if on is None else {"on": on})
        return existing(await (await self.store()).change(
            person.hashed_id(), id, lambda s: s.model_copy(update=kept)), f"skill '{id}'")

    async def delete(self, person: Principal, id: str) -> None:
        existing(await (await self.store()).delete(person.hashed_id(), id), f"skill '{id}'")

    async def draft(self, person: Principal, thread: str) -> Draft:
        """One written down from one of the person's chats (its stored thread). It is kept nowhere: they read it, change
        it and add it."""
        turns = [t for t in await self.keystone.turns(thread) if t.get("text")]
        if not turns:
            raise NotFoundError("there is no answered question in this chat")
        models = self.keystone.builder.models
        return await drafted(models, self.config.model, turns, most=self.config.chars, person=person.user_id)

    def checked(self, **said: str) -> dict[str, str]:
        kept = {k: v.strip() if k == "text" else " ".join(v.split()) for k, v in said.items()}
        for field, value in kept.items():
            if not value:
                raise SkillError(f"a skill needs its `{field}`")
            if len(value) > (most := LONGEST.get(field, self.config.chars)):
                raise SkillError(f"the `{field}` of a skill may have {most:,} characters, this has {len(value):,}")
        return kept

    async def _free(self, person: Principal, name: str, but: str | None = None) -> None:
        if any(s.name.casefold() == name.casefold() and s.id != but for s in await self.all(person)):
            raise SkillError(f"there is a skill “{name}” already", fix="change that one, or take another name")

    async def _note(self, ctx: RunContext) -> None:
        """The run knows the person's skills. One it opened before it moved to another server counts as opened."""
        if not (self.keystone.features.skills and self._followed()):
            return
        ctx.services[THERE] = there = [s for s in await self.all(ctx.principal) if s.on]
        for skill in there:
            if skill.name in (ctx.service(READ) or []):
                follow(ctx, skill)

    def _told(self, ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        """What stands after the question for an agent that can open them (a context provider)."""
        there: list[Skill] = ctx.service(THERE) or []
        if not there:
            return None
        shown = there
        if len(there) > self.config.shown:
            fits = ranked(BM25([words(f"{s.name} {s.when}") for s in there]).scores(words(question)))
            first = [*fits, *(i for i in range(len(there)) if i not in set(fits))]
            shown = [there[i] for i in sorted(first[:self.config.shown])]
        left = len(there) - len(shown)
        return "\n".join([
            f"The person wrote down how they want some work done. When one of these fits the question, open it with "
            f"`{SKILL}` before you begin, and follow it.", *(f"- {s.name}: {s.when}" for s in shown),
            *([f"({left} more that seem to fit less; when they name one, open it.)"] if left else [])])


def follow(ctx: RunContext, skill: Skill) -> None:
    """The run follows it: its words count as the person's own, so a figure they set there is theirs to use."""
    add_own_words(ctx, skill.text)
    read = ctx.services.setdefault(READ, [])
    if skill.name not in read:
        read.append(skill.name)
