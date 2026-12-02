from typing import Any

from foundation.transport.http import ClientError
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
        custom_session_message_writer: CustomSessionMessageWriter | None = None,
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
                writer=writer,
                session_id=self.session_id,
                node_name=self.node_name,
                execution_order=execution_order,
            )
        # The service's text can quote internal hosts or its response body, so it is only logged.
        except (ClientError, RuntimeError, TimeoutError, ValueError) as e:
            logger.opt(exception=e).error(
                "Knowledge search failed: {error} (session_id={session_id}, node_name={node_name})",
                error=str(e),
                session_id=self.session_id,
                node_name=self.node_name,
            )
            raise KnowledgeSearchError(
                f"{self._display_name()} couldn't search its collection."
            ) from e

        if not results:
            return "No relevant results were found in the knowledge collection."

        return "\n\n".join(results)
