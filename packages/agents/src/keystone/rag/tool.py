"""`search_docs`: passages and tables of the project's collections, held to be cited by document and page."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any, Literal

from langchain_core.tools import BaseTool
from pydantic import Field, create_model

from keystone.core.check import using
from keystone.core.errors import KeystoneError, Problem
from keystone.core.holding import refused
from keystone.core.results import utcnow
from keystone.core.run import current
from keystone.core.specs import AgentSpec
from keystone.core.tooling import Runtime, own_tool
from keystone.documents.showing import Shown, Source, hold_tables, hold_text, placed
from keystone.rag.collection import Found
from keystone.rag.knowledge import Knowledge
from keystone.rag.reading import NAME as READ_DOCUMENT

NAME = "search_docs"
KNOWLEDGE_TOOLS = frozenset({NAME, READ_DOCUMENT})
"""Tools the `rag` feature switch takes away."""
CLOSE = " [only comes close]"


def knowledge_problems(agents: Mapping[str, AgentSpec], knowledge: Knowledge) -> list[Problem]:
    """What searching documents still needs: collections that are set up, and that the agents name rightly."""
    found = knowledge.problems()
    for tool, what in ((NAME, "search"), (READ_DOCUMENT, "read in")):
        if not knowledge and (names := using(tool, agents)):
            found.append(Problem(code="knowledge.none", fix="add one under `knowledge:`",
                                 message=f"{names} use {tool}, and there is no collection to {what}"))
    for agent in agents.values():
        for name in (n for n in agent.knowledge if n not in knowledge.config):
            found.append(Problem(code="knowledge.unknown", message=f"{agent.name}: there is no collection '{name}'",
                                 fix=f"there are: {', '.join(knowledge) or 'none'}"))
    return found


def _head(found: Found) -> str:
    of = f" of {found.searched} documents" if found.searched else ""
    looked = [h.helps for h in found.hits if h.helps is not None]
    second = f" A second look found {sum(looked) or 'none'} of them to help." if looked else ""
    if 0 < sum(looked) < len(looked):
        second += " The others only come close."
    return (f"The {len(found.hits)} best matches{of}, not all there is.{second} Read them: when none answers the "
            "question, search again in other words, or say that the documents don't tell.")


def _shown(ctx: Any, name: str, question: str, found: Found, show_chars: int, opens: bool) -> Shown:
    source = Source(kind="passage", tool=NAME, what="document", named="file", args={"collection": name,
                    "question": question}, show_chars=show_chars, caveats=found.notes, has_pages=True,
                    read_at=found.read_at or utcnow())
    texts = [h for h in found.hits if h.table is None]
    views, ids = [], []
    if texts:
        lines = [placed(h.text, h.page, h.heading, document=h.document, note=CLOSE if h.helps is False else "",
                        pictures=[h.page] if h.picture and h.page else [])
                 for h in texts]
        view, made = hold_text(ctx, source, {"collection": name}, [h.passage for h in texts], lines)
        around = f"{{{made['result_ids'][0]}.passages[0]}}"
        views.append(view + (f"\nWhat stands before and after a passage: {READ_DOCUMENT}(around='{around}')." if opens
                             else ""))
        ids += made["result_ids"]
    for hit in found.hits:
        if hit.table is not None:
            view, made = hold_tables(ctx, source, {"file": hit.document}, [hit.table])
            views.append(view if hit.helps is not False else f"This table{CLOSE.lower()}:\n{view}")
            ids += made["result_ids"]
    return "\n\n".join([_head(found), *views]), {"result_ids": ids}


def search_docs_tool(knowledge: Knowledge, names: Sequence[str] | None = None, opened: Collection[str] = ()
                     ) -> BaseTool:
    """The tool over these collections (default: all). Who may read which is asked on every search. `opened`: those the
    agent can read on in, which it is then told of."""
    offered = tuple(names or knowledge)
    fields: dict[str, Any] = {
        "question": (str, Field(description="what you want to know, as a full question: it is searched by its words "
                                            "and by its meaning")),
        "document": (str | None, Field(default=None, description="only documents with this in their name"))}
    if len(offered) > 1:
        which: Any = Literal[offered]
        fields["collection"] = (which, Field(description="where to search"))
    args = create_model("SearchDocs", **fields)

    async def search_docs(question: str, runtime: Runtime, document: str | None = None,
                          collection: str = offered[0]) -> Shown:
        ctx = current(runtime)
        try:
            found = await knowledge.collection(collection).search(question, ctx.principal, within=document)
        except KeystoneError as exc:
            return refused(f"Not searched: {exc.advice}")
        if not found.hits:
            return refused(f"Nothing in '{collection}' answers that. Try other words, or say that the documents don't "
                           "tell.")
        return _shown(ctx, collection, question, found, knowledge.config[collection].show_chars, collection in opened)

    about = "\n".join(f"- {name}: {knowledge.config[name].about}" for name in offered)
    return own_tool(search_docs, schema=args, holds=True, description=(
        f"Search documents for the passages and tables that answer a question. What is there:\n{about}"))
