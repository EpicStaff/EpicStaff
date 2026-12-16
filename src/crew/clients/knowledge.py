from typing import Any

import httpx
from foundation.transport.http import AsyncClient, ClientRateLimitError
from src.shared.enums.knowledge_new import RAGStrategy
from src.shared.models import FoundChunk, SearchConfig, SearchOutcome, SearchUsage
from src.shared.spend import spend_refusal

# knowledge_new's uvicorn closes a keep-alive connection after 5 s idle (its default). Ours must
# expire first: a request sent on a connection the server is closing at that moment is reset
# and surfaces as httpx.ReadError.
KEEPALIVE_EXPIRY_SECONDS = 2.0


class KnowledgeClient(AsyncClient):
    """Async client for knowledge_new's search API, shared by every session crew runs.

    Built like any httpx client (`base_url`, `transport`, ...); the connection limits are
    fixed here because they follow from how knowledge_new serves connections.
    """

    def __init__(self, *, base_url: str, **httpx_options) -> None:
        super().__init__(
            base_url=base_url,
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=KEEPALIVE_EXPIRY_SECONDS,
            ),
            **httpx_options,
        )

    async def search_with_usage(
        self,
        strategy: RAGStrategy,
        rag_id: int,
        query: str,
        search_config: SearchConfig,
        timeout: float,
        embedding_api_key: str | None,
        llm_api_key: str | None,
        org_id: int | None,
        session_id: int | None,
        embedding_extra_headers: dict[str, str] | None = None,
        llm_extra_headers: dict[str, str] | None = None,
        embedding_connection: dict[str, str] | None = None,
        embedding_parameters: dict[str, Any] | None = None,
        llm_connection: dict[str, str] | None = None,
        llm_parameters: dict[str, Any] | None = None,
        embedding_main_secret_argument: str = "api_key",
        llm_main_secret_argument: str = "api_key",
    ) -> SearchOutcome:
        """Search a RAG, returning its result with the embedding usage knowledge_new reports.

        The search's provider calls are charged to `org_id` and counted in the session's
        total; without an organisation, knowledge_new checks no spend limit.

        Raises:
            SpendLimitReached: knowledge_new refused the search at the organisation's spend limit.
            ClientTimeoutError: knowledge_new did not answer within `timeout` seconds.
            ClientConnectionError: knowledge_new could not be reached.
            ClientHTTPStatusError: knowledge_new answered with a non-2xx status.
        """
        try:
            response = await self.post(
                f"rags/{strategy}/{rag_id}/search/",
                json={
                    "query": query,
                    "org_id": org_id,
                    "session_id": session_id,
                    "search_config": search_config.model_dump(mode="json"),
                    "embedding_api_key": embedding_api_key,
                    "llm_api_key": llm_api_key,
                    "embedding_extra_headers": embedding_extra_headers or {},
                    "llm_extra_headers": llm_extra_headers or {},
                    "embedding_connection": embedding_connection or {},
                    "embedding_parameters": embedding_parameters or {},
                    "llm_connection": llm_connection or {},
                    "llm_parameters": llm_parameters or {},
                    "embedding_main_secret_argument": embedding_main_secret_argument,
                    "llm_main_secret_argument": llm_main_secret_argument,
                },
                timeout=timeout,
            )
        except ClientRateLimitError as error:
            refusal = spend_refusal(error.response)
            if refusal is not None:
                raise refusal from error
            raise
        body = response.json()
        result = body["result"]
        if isinstance(result, list):
            result = [FoundChunk(**d) for d in result]
        return SearchOutcome(result=result, usage=SearchUsage(**body.get("usage", {})))
