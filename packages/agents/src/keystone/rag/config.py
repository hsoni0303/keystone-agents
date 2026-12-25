"""`knowledge:` in keystone.yaml: named collections of documents agents may search.

```yaml
knowledge:
  handbook:
    about: The staff handbook, on leave, pay and conduct.
    sources: [./documents/handbook]
    embeddings: embedder            # one of your models:, on a server that gives embeddings
    order: {model: small}           # a model puts what was found in order
    roles: [staff]
  wiki:
    about: The team's wiki.
    retriever: my_wiki:retriever    # any LangChain retriever, in place of ours
```
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict


def _impl(value: Any) -> Any:
    return {"impl": value} if isinstance(value, str) else value


class OrderConfig(Strict):
    """A second look at the best of what was found: what helps comes first."""

    model: str | None = Field(default=None, description="one of your `models:`")
    by: Literal["asking", "scoring"] = Field(default="asking", description=(
        "`asking`: a chat model reads the passages and names those that help, best first; `scoring`: a reranking model "
        "scores each, over the server's `/rerank`"))
    impl: ImplSpec | None = Field(default=None, description=(
        "your own: called with the question and the texts, gives their places, best first"))
    of: int = Field(default=30, ge=2, le=200, description="how many passages it is given; under 30 it helps less")

    _short = field_validator("impl", mode="before")(_impl)

    @model_validator(mode="after")
    def _one(self) -> OrderConfig:
        if (self.model is None) == (self.impl is None):
            raise ValueError("give either a `model` or an `impl`")
        return self


class CollectionConfig(Strict):
    about: str = Field(description="what is in it, as agents read it to choose where to search")
    sources: list[str] = Field(default_factory=list, description="files and folders, relative to the project")
    retriever: ImplSpec | None = Field(default=None, description=(
        "a LangChain retriever, or a function that makes one, as pkg.mod:name; in place of `sources`"))
    roles: list[str] = Field(default_factory=list, description="who may search it (default: everyone)")
    embeddings: str | ImplSpec | None = Field(default=None, description=(
        "for search by meaning: one of your `models:`, or LangChain embeddings as {impl: pkg.mod:name}; none: by "
        "words alone"))
    meaning: float = Field(default=0.6, ge=0, le=1, description=(
        "the weight of meaning when both are used; the rest is for words"))
    order: OrderConfig | None = Field(default=None, description="a second look at the best that was found")
    show: int = Field(default=6, ge=1, le=50, description="passages given to the agent")
    show_chars: int = Field(default=16_000, gt=0, description="text shown at once; the rest stays held")
    opens: bool = Field(default=True, description=(
        "agents may read on in a document they found (`read_document`): around a passage, or some pages"))
    dir: str = Field(default="var/knowledge", description="folder for the index, relative to the project")

    _short = field_validator("retriever", mode="before")(_impl)

    @model_validator(mode="after")
    def _one_kind(self) -> CollectionConfig:
        if bool(self.sources) == (self.retriever is not None):
            raise ValueError("give either `sources` or a `retriever`")
        return self

    @property
    def can_open(self) -> bool:
        """Whether there are documents of ours to read on in: a retriever gives passages only."""
        return self.opens and self.retriever is None


KnowledgeSection = dict[str, CollectionConfig]
