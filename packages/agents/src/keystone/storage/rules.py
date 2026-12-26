"""Where people's standing rules are kept, in this process or in Postgres."""

from __future__ import annotations

from typing import Protocol

from keystone.core.ruling import Rule
from keystone.storage.database import Storage
from keystone.storage.shared import as_json, one_at_a_time


class RuleStore(Protocol):
    async def put(self, rule: Rule, *, most: int) -> bool:
        """Keep it, in the place of the person's rule for the same calls. False when they have `most` already."""
        ...

    async def of(self, owner: str) -> list[Rule]:
        """The person's, the oldest first."""
        ...

    async def delete(self, owner: str, id: str) -> bool: ...


def _same_calls(one: Rule, other: Rule) -> bool:
    return (one.tool, one.where, one.chat) == (other.tool, other.where, other.chat)


class RulesHere:
    """Rules kept in this process."""

    def __init__(self) -> None:
        self._rules: dict[str, Rule] = {}

    async def put(self, rule: Rule, *, most: int) -> bool:
        theirs = await self.of(rule.owner)
        before = [r for r in theirs if _same_calls(r, rule)]
        if not before and len(theirs) >= most:
            return False
        for old in before:
            del self._rules[old.id]
        self._rules[rule.id] = rule
        return True

    async def of(self, owner: str) -> list[Rule]:
        return sorted((r for r in self._rules.values() if r.owner == owner), key=lambda r: (r.created_at, r.id))

    async def delete(self, owner: str, id: str) -> bool:
        found = self._rules.get(id)
        return found is not None and found.owner == owner and self._rules.pop(id, None) is not None


class LastingRules:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def put(self, rule: Rule, *, most: int) -> bool:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_rule", rule.owner)
            rows = await (await conn.execute("SELECT body FROM keystone_rule WHERE owner = %s",
                                             (rule.owner,))).fetchall()
            theirs = [Rule.model_validate(row["body"]) for row in rows]
            before = [r.id for r in theirs if _same_calls(r, rule)]
            if not before and len(theirs) >= most:
                return False
            await conn.execute("DELETE FROM keystone_rule WHERE id = ANY(%s)", (before,))
            await conn.execute("INSERT INTO keystone_rule (id, owner, body) VALUES (%s, %s, %s)",
                               (rule.id, rule.owner, as_json(rule)))
        return True

    async def of(self, owner: str) -> list[Rule]:
        found = await self.storage.records(Rule, "SELECT body FROM keystone_rule WHERE owner = %s", (owner,))
        return sorted(found, key=lambda r: (r.created_at, r.id))

    async def delete(self, owner: str, id: str) -> bool:
        return bool(await self.storage.do("DELETE FROM keystone_rule WHERE owner = %s AND id = %s", (owner, id)))
