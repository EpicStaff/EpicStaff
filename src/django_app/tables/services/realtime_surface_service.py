from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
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
    llm_config_connection,
)
from loguru import logger
from rbac.authorship import OMIT_AUTHORSHIP_CONTEXT_KEY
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
from tables.services.machine_file_access.compiler import (
    CompiledFileAccess,
    MachineFileAccessCompiler,
)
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
    # What the chat's storage-using tools may reach: compiled from the same surfaces.
    storage_access: CompiledFileAccess = field(
        default_factory=lambda: CompiledFileAccess(entries=())
    )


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


def _surfaces_reaching_realtime(
    default_rows: Iterable[tuple[int, str]], owned_surface_ids: Iterable[int]
) -> list[int]:
    """The surfaces a realtime chat with an agent gets, by id: the one rule of which do.

    Its default surfaces placed for all or realtime, then the surfaces it owns that have
    no default-surface row. Any row for a surface, whatever its place, opts an owned
    surface out of that implicit "all", even one scoping it to chat or flow.

    Args:
        default_rows: The agent's default-surface rows as (surface id, place).
        owned_surface_ids: The surfaces the agent owns, in the order they are combined.
    """
    default_rows = list(default_rows)
    explicit_surface_ids = {surface_id for surface_id, _ in default_rows}
    return [
        *(
            surface_id
            for surface_id, place in default_rows
            if place in (SurfacePlace.ALL, SurfacePlace.REALTIME)
        ),
        *(surface_id for surface_id in owned_surface_ids if surface_id not in explicit_surface_ids),
    ]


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
        """Resolve the chat's tools, knowledge and file access from the agent's realtime surfaces.

        The surfaces are the agent's default surfaces placed for ALL or REALTIME, plus its
        owned surfaces that have no default-surface row. Their file rows combine into the
        one file access every storage-using tool of the chat runs with.
        """
        combined_surface = self._build_combined_surface(agent_definition)
        org_id = agent_definition.org_id

        storage_access = self._compile_storage_access(
            combined_surface["storage_items"], org_id=org_id
        )
        tools = self._resolve_python_tools(
            combined_surface["python_tools"],
            storage_access=storage_access,
            storage_org_prefix=org_storage_prefix(org_id) if org_id is not None else None,
            org_id=org_id,
        )
        self._warn_on_mcp_tools(combined_surface["mcp_tools"])

        knowledge_res = self._resolve_knowledge(combined_surface["knowledge"])

        return RealtimeAgentSurfaceResolution(
            tools=tools,
            storage_access=storage_access,
            **vars(knowledge_res),
        )

    def _build_combined_surface(self, agent_definition: AgentDefinition) -> dict:
        default_rows = list(
            AgentDefaultSurface.objects.filter(agent_definition=agent_definition).select_related(
                "surface"
            )
        )
        owned_surfaces = list(agent_definition.owned_surfaces.all())
        surfaces_by_id = {row.surface_id: row.surface for row in default_rows} | {
            surface.id: surface for surface in owned_surfaces
        }
        surfaces = [
            surfaces_by_id[surface_id]
            for surface_id in _surfaces_reaching_realtime(
                [(row.surface_id, row.place) for row in default_rows],
                [surface.id for surface in owned_surfaces],
            )
        ]

        # Combining reads only the surfaces' rules, so authorship is never loaded.
        surface_dicts = [
            SurfaceReadSerializer(surface, context={OMIT_AUTHORSHIP_CONTEXT_KEY: True}).data
            for surface in surfaces
        ]
        return SurfaceCombineService.combine(surface_dicts)

    def _resolve_python_tools(
        self,
        python_tool_entries: list[dict],
        storage_access: CompiledFileAccess,
        storage_org_prefix: str | None,
        org_id: int | None,
    ) -> list[BaseToolData]:
        connections = [
            CombinedSurfacePythonToolData(**entry)
            for entry in python_tool_entries
            if entry["mode"] == "allow"
        ]
        python_tools_by_id = {
            python_tool.pk: python_tool
            for python_tool in PythonCodeTool.objects.filter(
                pk__in={connection.python_tool for connection in connections}
            ).select_related("python_code__venv")
        }
        tools = []
        # One payload per connection: a tool connected twice is two functions for the model.
        for connection in connections:
            python_tool = python_tools_by_id.get(connection.python_tool)
            if python_tool is None:
                continue
            # A storage tool with no files to reach is kept (not dropped, not an
            # error): no storage account is minted for the chat, and the realtime
            # service tells the model the tool has no files when it is called.
            tools.append(
                self.converter_service.convert_tool_to_base_tool_pydantic(
                    python_tool,
                    storage_access=storage_access,
                    storage_org_prefix_override=storage_org_prefix,
                    org_id_override=org_id,
                    connection=connection,
                )
            )
        return tools

    @staticmethod
    def _compile_storage_access(
        storage_item_entries: list[dict], org_id: int | None
    ) -> CompiledFileAccess:
        """Compile the combined surface's file rows, deny rows included, of the agent's own org."""
        if not storage_item_entries or org_id is None:
            return CompiledFileAccess(entries=())
        files_by_id = StorageFile.objects.filter(
            pk__in=[entry["storage_file"] for entry in storage_item_entries], org_id=org_id
        ).in_bulk()
        return MachineFileAccessCompiler().compile(
            (
                files_by_id[entry["storage_file"]].path,
                files_by_id[entry["storage_file"]].item_type,
                entry["can_list"],
                entry["can_view"],
                entry["can_edit"],
                entry["can_delete"],
            )
            for entry in storage_item_entries
            if entry["storage_file"] in files_by_id
        )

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

    def _rag_lookup_latest(
        self, rag: NaiveRag | GraphRag, rag_cls, rag_status_cls, collection_id: int
    ) -> bool:
        if rag is None or rag.rag_status != rag_status_cls.COMPLETED:
            logger.warning(
                "No completed {} for collection {}, skipping.",
                rag_cls.__name__,
                collection_id,
            )
            return False
        return True

    def _resolve_naive_rag(
        self, collection_id: int, naive_config: dict
    ) -> RealtimeKnowledgeResolution:
        naive_rag = RagLookupService.latest_rag(NaiveRag, collection_id, pk_field="naive_rag_id")
        is_valid = self._rag_lookup_latest(
            naive_rag, NaiveRag, NaiveRag.NaiveRagStatus, collection_id
        )
        if not is_valid:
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
        )

    def _resolve_graph_rag(
        self, collection_id: int, knowledge: dict
    ) -> RealtimeKnowledgeResolution:
        graph_rag = RagLookupService.latest_rag(GraphRag, collection_id, pk_field="graph_rag_id")
        is_valid = self._rag_lookup_latest(
            graph_rag, GraphRag, GraphRag.GraphRagStatus, collection_id
        )
        if not is_valid:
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
        )
