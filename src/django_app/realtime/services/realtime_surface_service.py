from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agents.models.agent_models import (
    AgentDefaultSurface,
    AgentDefinition,
    SurfacePlace,
)
from agents.serializers.surface_serializers import SurfaceReadSerializer
from agents.services.surface_combine_service import SurfaceCombineService
from ai_models.services.config_parameters import (
    embedding_config_parameters,
    llm_config_parameters,
)
from ai_models.services.connection_arguments import (
    embedding_config_connection,
    embedding_config_main_secret_argument,
    llm_config_connection,
    llm_config_main_secret_argument,
)
from loguru import logger
from rbac.authorship import OMIT_AUTHORSHIP_CONTEXT_KEY
from rbac.scoping.fields import org_visible_queryset
from src.shared.models import (
    BaseToolData,
    CombinedSurfacePythonToolData,
    GraphRagBasicSearchParams,
    GraphRagDriftSearchParams,
    GraphRagGlobalSearchParams,
    GraphRagLocalSearchParams,
    GraphRagSearchConfig,
    NaiveRagSearchConfig,
    RagSearchConfig,
)
from storage_credentials.resource_names import org_storage_prefix
from tables.models.graph_models import StorageFile
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.models.python_models import PythonCodeTool
from tables.services.rag_lookup_service import RagLookupService

if TYPE_CHECKING:
    from tables.services.converter_service import ConverterService


@dataclass
class RealtimeAgentSurfaceResolution:
    tools: list[BaseToolData]
    knowledge_collection_id: int | None
    rag_type_id: str | None
    rag_search_config: RagSearchConfig | None
    rag_embedder_api_key_secret_id: int | None = None
    rag_llm_api_key_secret_id: int | None = None
    rag_embedder_extra_headers: dict[str, str] | None = None
    rag_llm_extra_headers: dict[str, str] | None = None
    rag_embedder_connection: dict[str, str] | None = None
    rag_llm_connection: dict[str, str] | None = None
    rag_embedder_parameters: dict[str, Any] | None = None
    rag_llm_parameters: dict[str, Any] | None = None
    rag_embedder_main_secret_argument: str = "api_key"
    rag_llm_main_secret_argument: str = "api_key"


@dataclass
class RealtimeKnowledgeResolution:
    knowledge_collection_id: int | None = None
    rag_type_id: str | None = None
    rag_search_config: RagSearchConfig | None = None
    rag_embedder_api_key_secret_id: int | None = None
    rag_llm_api_key_secret_id: int | None = None
    rag_embedder_extra_headers: dict[str, str] | None = None
    rag_llm_extra_headers: dict[str, str] | None = None
    rag_embedder_connection: dict[str, str] | None = None
    rag_llm_connection: dict[str, str] | None = None
    rag_embedder_parameters: dict[str, Any] | None = None
    rag_llm_parameters: dict[str, Any] | None = None
    rag_embedder_main_secret_argument: str = "api_key"
    rag_llm_main_secret_argument: str = "api_key"


GRAPH_SEARCH_CONFIG_FIELDS: tuple[tuple[str, type], ...] = (
    ("graph_basic_search_config", GraphRagBasicSearchParams),
    ("graph_local_search_config", GraphRagLocalSearchParams),
    ("graph_global_search_config", GraphRagGlobalSearchParams),
    ("graph_drift_search_config", GraphRagDriftSearchParams),
)


class RealtimeSurfaceService:
    """Resolves an AgentDefinition's realtime tools + knowledge from its default surfaces."""

    def __init__(self, converter_service: ConverterService):
        self.converter_service = converter_service

    def resolve(self, agent_definition: AgentDefinition) -> RealtimeAgentSurfaceResolution:
        combined_surface = self._build_combined_surface(agent_definition)

        storage_allowed_paths, storage_org_prefix = self._resolve_storage_grants(
            combined_surface["storage_items"],
            org_id=agent_definition.org_id,
        )
        tools = self._resolve_python_tools(
            combined_surface["python_tools"],
            storage_allowed_paths=storage_allowed_paths,
            storage_org_prefix=storage_org_prefix,
            org_id=agent_definition.org_id,
        )
        self._warn_on_mcp_tools(combined_surface["mcp_tools"])

        knowledge_res = self._resolve_knowledge(combined_surface["knowledge"])

        return RealtimeAgentSurfaceResolution(
            tools=tools,
            **vars(knowledge_res),
        )

    def _build_combined_surface(self, agent_definition: AgentDefinition) -> dict:
        all_default_surfaces = list(
            AgentDefaultSurface.objects.filter(agent_definition=agent_definition).select_related(
                "surface"
            )
        )
        # Any explicit row for a surface — regardless of place — opts it out of
        # the implicit-ALL fallback below, even if that row scopes it to chat/flow.
        explicit_surface_ids = {row.surface_id for row in all_default_surfaces}

        surfaces = [
            row.surface
            for row in all_default_surfaces
            if row.place in (SurfacePlace.ALL, SurfacePlace.REALTIME)
        ]
        for surface in agent_definition.owned_surfaces.all():
            if surface.id not in explicit_surface_ids:
                surfaces.append(surface)

        # Combining reads only the surfaces' rules, so authorship is never loaded.
        surface_dicts = [
            SurfaceReadSerializer(surface, context={OMIT_AUTHORSHIP_CONTEXT_KEY: True}).data
            for surface in surfaces
        ]
        return SurfaceCombineService.combine(surface_dicts)

    def _resolve_python_tools(
        self,
        python_tool_entries: list[dict],
        storage_allowed_paths: list[str],
        storage_org_prefix: str | None,
        org_id: int | None,
    ) -> list[BaseToolData]:
        """Build one tool payload per ALLOW connection of the combined surface.

        Only tools the agent definition's org can see (built-ins and its own) are
        resolved; a connection to any other tool is skipped like a deleted one.
        """
        connections = [
            CombinedSurfacePythonToolData(**entry)
            for entry in python_tool_entries
            if entry["mode"] == "allow"
        ]
        python_tools_by_id = {
            python_tool.pk: python_tool
            for python_tool in org_visible_queryset(PythonCodeTool, org_id)
            .filter(pk__in={connection.python_tool for connection in connections})
            .select_related("python_code__venv")
        }
        tools = []
        # One payload per connection: a tool connected twice is two functions for the model.
        for connection in connections:
            python_tool = python_tools_by_id.get(connection.python_tool)
            if python_tool is None:
                continue
            # A storage tool with no attached files is kept (not dropped, not an
            # error): no storage account is minted for the chat, and the realtime
            # service tells the model the tool has no files when it is called.
            tools.append(
                self.converter_service.convert_tool_to_base_tool_pydantic(
                    python_tool,
                    storage_allowed_paths_override=storage_allowed_paths,
                    storage_org_prefix_override=storage_org_prefix,
                    org_id_override=org_id,
                    connection=connection,
                )
            )
        return tools

    def _resolve_storage_grants(
        self, storage_item_entries: list[dict], org_id: int | None
    ) -> tuple[list[str], str | None]:
        """Resolve allowed storage paths + org prefix from the agent-definition's
        own surface, mirroring the inclusion rule in
        `base_node_payload_service.BaseNodePayloadService._build_s3_pool`: a
        `StorageFile` qualifies if it has any ALLOW flag among
        can_list/can_view/can_edit/can_delete.
        """
        allowed_file_ids = [
            entry["storage_file"]
            for entry in storage_item_entries
            if "allow"
            in (
                entry.get("can_list", "unset"),
                entry.get("can_view", "unset"),
                entry.get("can_edit", "unset"),
                entry.get("can_delete", "unset"),
            )
        ]
        if not allowed_file_ids or org_id is None:
            return [], None

        storage_files = list(StorageFile.objects.filter(pk__in=allowed_file_ids, org_id=org_id))
        if not storage_files:
            return [], None

        allowed_paths = [storage_file.path for storage_file in storage_files]
        storage_org_prefix = org_storage_prefix(org_id)
        return allowed_paths, storage_org_prefix

    def _warn_on_mcp_tools(self, mcp_tool_entries: list[dict]) -> None:
        for entry in mcp_tool_entries:
            if entry["mode"] != "allow":
                continue

            logger.warning(
                "MCP tool {} skipped for realtime agent — realtime service has no MCP executor.",
                entry["mcp_tool"],
            )

    def _resolve_knowledge(self, knowledge_entries: list[dict]) -> RealtimeKnowledgeResolution:
        if not knowledge_entries:
            return RealtimeKnowledgeResolution()

        if len(knowledge_entries) > 1:
            logger.warning(
                "Realtime agent combined surface has {} knowledge collections, only the first is used.",
                len(knowledge_entries),
            )

        knowledge = knowledge_entries[0]
        collection_id = knowledge["collection"]

        if knowledge.get("naive_search_config") is not None:
            return self._resolve_naive_rag(collection_id, knowledge["naive_search_config"])

        if any(knowledge.get(key) is not None for key, _ in GRAPH_SEARCH_CONFIG_FIELDS):
            return self._resolve_graph_rag(collection_id, knowledge)

        logger.warning("Collection {} has no usable RAG search config, skipping.", collection_id)
        return RealtimeKnowledgeResolution()

    @staticmethod
    def _log_no_searchable_rag(rag_cls, collection_id: int) -> None:
        logger.warning(
            "No searchable {} for collection {}, skipping.",
            rag_cls.__name__,
            collection_id,
        )

    def _resolve_naive_rag(
        self, collection_id: int, naive_config: dict
    ) -> RealtimeKnowledgeResolution:
        naive_rag = RagLookupService.searchable_rag(
            NaiveRag, collection_id, pk_field="naive_rag_id"
        )
        if naive_rag is None:
            self._log_no_searchable_rag(NaiveRag, collection_id)
            return RealtimeKnowledgeResolution()

        rag_type_id = f"naive:{naive_rag.naive_rag_id}"
        rag_search_config = NaiveRagSearchConfig(
            search_limit=naive_config["search_limit"],
            similarity_threshold=float(naive_config["similarity_threshold"]),
        )
        embedder_secret_id = naive_rag.embedder.api_key_secret_id if naive_rag.embedder else None
        # Naive RAG has no LLM call (no completion-model synthesis step) —
        # only graph RAG carries an `llm` FK. Leave the LLM secret id unset.
        return RealtimeKnowledgeResolution(
            collection_id,
            rag_type_id,
            rag_search_config,
            embedder_secret_id,
            None,
            rag_embedder_extra_headers=(
                naive_rag.embedder.extra_headers if naive_rag.embedder else None
            ),
            rag_embedder_connection=(
                embedding_config_connection(naive_rag.embedder) if naive_rag.embedder else None
            ),
            rag_embedder_parameters=(
                embedding_config_parameters(naive_rag.embedder) if naive_rag.embedder else None
            ),
            rag_embedder_main_secret_argument=(
                embedding_config_main_secret_argument(naive_rag.embedder)
                if naive_rag.embedder
                else "api_key"
            ),
        )

    def _resolve_graph_rag(
        self, collection_id: int, knowledge: dict
    ) -> RealtimeKnowledgeResolution:
        graph_rag = RagLookupService.searchable_rag(
            GraphRag, collection_id, pk_field="graph_rag_id"
        )
        if graph_rag is None:
            self._log_no_searchable_rag(GraphRag, collection_id)
            return RealtimeKnowledgeResolution()

        rag_type_id = f"graph:{graph_rag.graph_rag_id}"

        search_params = None
        for key, params_cls in GRAPH_SEARCH_CONFIG_FIELDS:
            config = knowledge.get(key)
            if config is not None:
                search_params = params_cls(**config)
                break

        rag_search_config = GraphRagSearchConfig(search_params=search_params)
        embedder_secret_id = graph_rag.embedder.api_key_secret_id if graph_rag.embedder else None
        llm_secret_id = graph_rag.llm.api_key_secret_id if graph_rag.llm else None
        return RealtimeKnowledgeResolution(
            collection_id,
            rag_type_id,
            rag_search_config,
            embedder_secret_id,
            llm_secret_id,
            rag_embedder_extra_headers=(
                graph_rag.embedder.extra_headers if graph_rag.embedder else None
            ),
            rag_llm_extra_headers=graph_rag.llm.extra_headers if graph_rag.llm else None,
            rag_embedder_connection=(
                embedding_config_connection(graph_rag.embedder) if graph_rag.embedder else None
            ),
            rag_llm_connection=llm_config_connection(graph_rag.llm) if graph_rag.llm else None,
            rag_embedder_parameters=(
                embedding_config_parameters(graph_rag.embedder) if graph_rag.embedder else None
            ),
            rag_llm_parameters=llm_config_parameters(graph_rag.llm) if graph_rag.llm else None,
            rag_embedder_main_secret_argument=(
                embedding_config_main_secret_argument(graph_rag.embedder)
                if graph_rag.embedder
                else "api_key"
            ),
            rag_llm_main_secret_argument=(
                llm_config_main_secret_argument(graph_rag.llm) if graph_rag.llm else "api_key"
            ),
        )
