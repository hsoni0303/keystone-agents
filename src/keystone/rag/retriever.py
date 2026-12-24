"""A collection as a LangChain retriever."""

from __future__ import annotations

import asyncio
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForRetrieverRun, CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from keystone.core.principal import Principal


class CollectionRetriever(BaseRetriever):
    collection: Any
    principal: Principal
    show: int | None = None

    async def _documents(self, query: str) -> list[Document]:
        found = await self.collection.search(query, self.principal, show=self.show)
        return [Document(page_content=hit.text, metadata={k: v for k, v in (
            ("source", hit.document), ("page", hit.page), ("heading", hit.heading),
            ("rows", hit.table.rows if hit.table else None)) if v is not None}) for hit in found.hits]

    async def _aget_relevant_documents(self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun
                                       ) -> list[Document]:
        return await self._documents(query)

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        return asyncio.run(self._documents(query))
