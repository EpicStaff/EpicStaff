from enum import StrEnum
from typing import Any

from foundation.transport.http import ClientConnectionError, ClientError, ClientHTTPStatusError
from langgraph.types import StreamWriter
from loguru import logger
from models.state import State
from services.graph.custom_message_writer import CustomSessionMessageWriter
from services.graph.events import StopEvent
from services.graph.exceptions import KnowledgeSearchError, RefusedTemplatePlaceholderError
from services.graph.nodes.base_node import BaseNode
from services.knowledge_search_service import KnowledgeSearchService
from src.shared.flow_templates import RefusedPlaceholderError, render_template
from src.shared.models import RagSearchConfig

# The node's output when `continue_on_search_error` skips a failed search. The agent reading
# it learns the search ran and failed, so it can say what it does not know.
_SEARCH_UNAVAILABLE_OUTPUT = (
    "Knowledge search is temporarily unavailable, so no results were retrieved."
)


class _SearchFailureCause(StrEnum):
    """The causes a Knowledge node shows on the session when its search fails."""

    SERVICE_UNAVAILABLE = (
        "Knowledge search failed: the knowledge service is unavailable, busy "
        "or did not answer in time."
    )
    SERVICE_FAILED = (
        "Knowledge search failed: the knowledge service could not run the search, "
        "for example because the embedding model failed."
    )
    BASE_NOT_READY = (
        "Knowledge search failed: the knowledge base is not ready yet "
        "(not indexed or still processing)."
    )


# 4xx answers that clear with time: 408 and 429, and 409, which knowledge_new sends for a
# RAG that is not ready yet (not indexed, still processing, graph artifacts not built).
# Any other 4xx, such as 404 for a deleted RAG, is the node's own configuration.
_TRANSIENT_CLIENT_ERROR_CAUSES = {
    408: _SearchFailureCause.SERVICE_UNAVAILABLE,
    409: _SearchFailureCause.BASE_NOT_READY,
    429: _SearchFailureCause.SERVICE_UNAVAILABLE,
}


def _skippable_search_failure(error: Exception) -> tuple[str, _SearchFailureCause] | None:
    """Return the log level and the session cause of a failure `continue_on_search_error`
    can skip, or None if it always fails the run.

    The level is for a skipped failure: a knowledge service that is down or failing logs at
    ERROR so alerting sees it; a busy service or a RAG that is not ready yet logs at WARNING.
    """
    if isinstance(error, ClientConnectionError | TimeoutError):
        return "ERROR", _SearchFailureCause.SERVICE_UNAVAILABLE
    if isinstance(error, ClientHTTPStatusError):
        if error.response.is_server_error:
            return "ERROR", _SearchFailureCause.SERVICE_FAILED
        cause = _TRANSIENT_CLIENT_ERROR_CAUSES.get(error.response.status_code)
        if cause is not None:
            return "WARNING", cause
    return None


class KnowledgeNode(BaseNode):
    TYPE = "KNOWLEDGE"
    LABEL = "Knowledge Retriever node"

    def __init__(
        self,
        session_id: int,
        node_name: str,
        stop_event: StopEvent,
        input_map: dict,
        output_variable_path: str | None,
        collection_id: int | None,
        rag_type_id: str | None,
        query: str,
        rag_search_config: RagSearchConfig | None,
        knowledge_search_service: KnowledgeSearchService,
        embedder_api_key: str | None = None,
        llm_api_key: str | None = None,
        embedder_extra_headers: dict[str, str] | None = None,
        llm_extra_headers: dict[str, str] | None = None,
        embedder_connection: dict[str, str] | None = None,
        embedder_parameters: dict[str, Any] | None = None,
        llm_connection: dict[str, str] | None = None,
        llm_parameters: dict[str, Any] | None = None,
        embedder_main_secret_argument: str = "api_key",
        llm_main_secret_argument: str = "api_key",
        custom_session_message_writer: CustomSessionMessageWriter | None = None,
        continue_on_search_error: bool = False,
        org_id: int | None = None,
    ):
        super().__init__(
            session_id=session_id,
            node_name=node_name,
            stop_event=stop_event,
            input_map=input_map,
            output_variable_path=output_variable_path,
            custom_session_message_writer=custom_session_message_writer,
        )
        self.collection_id = collection_id
        self.rag_type_id = rag_type_id
        self.query_template = query
        self.rag_search_config = rag_search_config
        self.knowledge_search_service = knowledge_search_service
        self.embedder_api_key = embedder_api_key
        self.llm_api_key = llm_api_key
        self.embedder_extra_headers = embedder_extra_headers
        self.llm_extra_headers = llm_extra_headers
        self.embedder_connection = embedder_connection
        self.embedder_parameters = embedder_parameters
        self.llm_connection = llm_connection
        self.llm_parameters = llm_parameters
        self.embedder_main_secret_argument = embedder_main_secret_argument
        self.llm_main_secret_argument = llm_main_secret_argument
        self.continue_on_search_error = continue_on_search_error
        self.org_id = org_id

    def _build_query(self, input_: Any) -> str:
        """Interpolate mapped variables into the template (`{name}`, `{name[key]}`).

        Partial-safe: a placeholder whose variable is absent is left intact
        instead of dropping the whole substitution; unmapped variables are logged.
        The FE composes the full query text. Empty template → empty query.

        Raises:
            RefusedTemplatePlaceholderError: The template holds a refused placeholder;
                raised before any search is made.
        """
        if not self.query_template:
            return ""
        if not isinstance(input_, dict):
            return self.query_template

        try:
            rendered = render_template(self.query_template, input_)
        except RefusedPlaceholderError as error:
            raise RefusedTemplatePlaceholderError(str(error)) from error
        if rendered.unrendered_reason:
            logger.warning(
                "Knowledge node '{}' query template not formattable: {}",
                self.node_name,
                rendered.unrendered_reason,
            )
        if rendered.missing:
            logger.warning(
                "Knowledge node '{}' query references unmapped variables: {}",
                self.node_name,
                sorted(set(rendered.missing)),
            )
        return rendered.text

    async def execute(
        self, state: State, writer: StreamWriter, execution_order: int, input_: Any
    ) -> str:
        query = self._build_query(input_)

        if not query.strip():
            raise KnowledgeSearchError(f"{self._display_name()} got an empty query.")

        rag_search_config = self.rag_search_config.model_dump() if self.rag_search_config else {}
        try:
            results = await self.knowledge_search_service.search_knowledges(
                sender="node",
                knowledge_collection_id=self.collection_id,
                rag_type_id=self.rag_type_id,
                query=query,
                rag_search_config=rag_search_config,
                stop_event=self.stop_event,
                rag_embedder_api_key=self.embedder_api_key,
                rag_llm_api_key=self.llm_api_key,
                rag_embedder_extra_headers=self.embedder_extra_headers,
                rag_llm_extra_headers=self.llm_extra_headers,
                rag_embedder_connection=self.embedder_connection,
                rag_embedder_parameters=self.embedder_parameters,
                rag_llm_connection=self.llm_connection,
                rag_llm_parameters=self.llm_parameters,
                rag_embedder_main_secret_argument=self.embedder_main_secret_argument,
                rag_llm_main_secret_argument=self.llm_main_secret_argument,
                writer=writer,
                session_id=self.session_id,
                node_name=self.node_name,
                execution_order=execution_order,
                org_id=self.org_id,
            )
        # SpendLimitReached is none of these: it stops the session, even when
        # `continue_on_search_error` is set.
        except (ClientError, TimeoutError, RuntimeError, ValueError) as error:
            # The switch skips only a knowledge service that is unreachable, timed out,
            # failing (5xx), busy (408, 429) or whose RAG is not ready yet (409). Any other
            # 4xx, a RuntimeError or a ValueError (the node's own RAG id or search config)
            # still fails the run.
            skippable = _skippable_search_failure(error)
            if skippable is not None and self.continue_on_search_error:
                log_level, cause = skippable
                self._report_skipped_search(
                    error, log_level, cause, query, rag_search_config, writer, execution_order
                )
                return _SEARCH_UNAVAILABLE_OUTPUT
            # The service's text can quote internal hosts or its response body, so it is only logged.
            logger.opt(exception=error).error(
                "Knowledge search failed: {error} (session_id={session_id}, node_name={node_name})",
                error=str(error),
                session_id=self.session_id,
                node_name=self.node_name,
            )
            message = f"{self._display_name()} couldn't search its collection."
            if skippable is not None:
                _, cause = skippable
                message = f"{message} {cause}"
            raise KnowledgeSearchError(message) from error

        if not results:
            return "No relevant results were found in the knowledge collection."

        return "\n\n".join(results)

    def _report_skipped_search(
        self,
        error: Exception,
        log_level: str,
        cause: str,
        query: str,
        rag_search_config: dict[str, Any],
        writer: StreamWriter,
        execution_order: int,
    ) -> None:
        """Log the failed search and show its cause on the session.

        The raw error stays in the log: it can carry the knowledge service's response body.
        """
        logger.opt(exception=error).log(
            log_level,
            "Knowledge search failed, node continues without results "
            "(session_id={session_id}, node_name={node_name})",
            session_id=self.session_id,
            node_name=self.node_name,
        )
        self.knowledge_search_service.add_failed_search_message(
            rag_type_id=self.rag_type_id,
            collection_id=self.collection_id,
            query=query,
            rag_search_config=rag_search_config,
            error=cause,
            writer=writer,
            session_id=self.session_id,
            node_name=self.node_name,
            execution_order=execution_order,
        )
