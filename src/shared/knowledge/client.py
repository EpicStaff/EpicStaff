from __future__ import annotations

import httpx
from loguru import logger
from pydantic import TypeAdapter

from ..models.knowledge import (
    GraphRagSearchConfig,
    NaiveRagSearchConfig,
    RagSearchConfig,
)
from ..models.knowledge_new import FoundChunk, SearchConfig, SearchOutcome, SearchUsage
from ..spend import spend_refusal
from .target import KnowledgeSearchTarget

_SEARCH_CONFIG = TypeAdapter(SearchConfig)
_RESULT = TypeAdapter(list[FoundChunk] | str)


def _to_search_config(config: RagSearchConfig) -> dict:
    """Convert the agent-side (old) search config to the knowledge_new wire dict.

    Field names line up 1-to-1; validating against ``SearchConfig`` fails loudly
    here if that ever drifts, instead of surfacing as a 4xx from knowledge_new.
    """
    if isinstance(config, NaiveRagSearchConfig):
        raw = {"rag_strategy": "naive", **config.model_dump(exclude={"rag_type"})}
    else:
        assert isinstance(config, GraphRagSearchConfig)
        params = config.search_params
        raw = {
            "rag_strategy": "graph",
            "method": params.search_method,
            **params.model_dump(exclude={"search_method"}),
        }
    return _SEARCH_CONFIG.validate_python(raw).model_dump(mode="json")


class KnowledgeClient:
    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self._base_url = base_url
        self._default_timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self._base_url, timeout=self._default_timeout)
            logger.info("KnowledgeClient started, base_url={}", self._base_url)

    async def stop(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            logger.info("KnowledgeClient stopped")

    async def search(
        self, target: KnowledgeSearchTarget, query: str, *, timeout: float
    ) -> list[FoundChunk] | str:
        return (await self.search_with_usage(target, query, timeout=timeout)).result

    async def search_with_usage(
        self, target: KnowledgeSearchTarget, query: str, *, timeout: float
    ) -> SearchOutcome:
        """Search like `search`, also returning the embedding usage knowledge_new reports.

        Raises:
            SpendLimitReached: knowledge_new refused the search at the organisation's
                spend limit.
            httpx.HTTPStatusError: knowledge_new answered with any other non-2xx status.
        """
        assert self._client is not None, "KnowledgeClient.start() must be called before search()"

        response = await self._client.post(
            f"rags/{target.rag_type}/{target.rag_id}/search/",
            json={
                "query": query,
                "org_id": target.org_id,
                "session_id": target.session_id,
                "search_config": _to_search_config(target.search_config),
                "embedding_api_key": target.embedder_api_key,
                "llm_api_key": target.llm_api_key,
                "embedding_extra_headers": target.embedder_extra_headers or {},
                "llm_extra_headers": target.llm_extra_headers or {},
                "embedding_connection": target.embedder_connection or {},
                "embedding_parameters": target.embedder_parameters or {},
                "llm_connection": target.llm_connection or {},
                "embedding_main_secret_argument": target.embedder_main_secret_argument,
                "llm_main_secret_argument": target.llm_main_secret_argument,
                "llm_parameters": target.llm_parameters or {},
            },
            timeout=timeout,
        )
        refusal = spend_refusal(response)
        if refusal is not None:
            raise refusal
        response.raise_for_status()
        body = response.json()
        return SearchOutcome(
            result=_RESULT.validate_python(body["result"]),
            usage=SearchUsage(**body.get("usage", {})),
        )
