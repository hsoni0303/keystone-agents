"""Every collection of a project."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

from keystone.core.errors import NotFoundError, Problem
from keystone.documents import ReadLimits
from keystone.documents.config import PictureConfig
from keystone.documents.pictures import See
from keystone.models import ConfiguredModels, ModelProvider
from keystone.rag.collection import Collection, index_path
from keystone.rag.config import CollectionConfig


class Knowledge:
    """The collections under `knowledge:`. Each is set up when it is first used."""

    def __init__(self, config: Mapping[str, CollectionConfig], models: ModelProvider, root: Path, *,
                 limits: ReadLimits | None = None, see: See | None = None, pictures: PictureConfig | None = None
                 ) -> None:
        self.config, self.models, self.root = dict(config), models, root
        self._limits, self._see, self._pictures = limits, see, pictures
        self._made: dict[str, Collection] = {}

    def __bool__(self) -> bool:
        return bool(self.config)

    def __iter__(self) -> Iterator[str]:
        return iter(self.config)

    def collection(self, name: str) -> Collection:
        if name not in self.config:
            raise NotFoundError(f"there is no collection '{name}'",
                                fix=f"there are: {', '.join(self.config) or 'none'}; add it under `knowledge:`")
        if name not in self._made:
            self._made[name] = Collection(name, self.config[name], self.models, self.root, limits=self._limits,
                                          see=self._see, pictures=self._pictures)
        return self._made[name]

    def problems(self) -> list[Problem]:
        """What is wrong with the collections' settings, and which are not indexed yet."""
        found = []
        known = self.models.names() if isinstance(self.models, ConfiguredModels) else None
        for name, one in self.config.items():
            for what, model in (("embeddings", one.embeddings), ("order.model", one.order and one.order.model)):
                if isinstance(model, str) and known is not None and model not in known:
                    found.append(Problem(code="knowledge.unknown_model",
                                         message=f"knowledge.{name}.{what}: there is no model '{model}'",
                                         fix=f"your models: {', '.join(known) or 'none'}"))
            for source in one.sources:
                if not (self.root / source).exists():
                    found.append(Problem(code="knowledge.no_source", fix="name a file or a folder of the project",
                                         message=f"knowledge.{name}.sources: there is no '{source}'"))
            if one.sources and not index_path(self.root, name, one).exists():
                found.append(Problem(code="knowledge.not_indexed", severity="warning",
                                     message=f"knowledge.{name} is not indexed yet",
                                     fix=f"run: keystone knowledge update {name}"))
        return found
