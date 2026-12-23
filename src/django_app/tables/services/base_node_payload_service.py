from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from agents.models import AgentDefinition
from agents.models.surface_models import StorageAccess
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from loguru import logger
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from src.shared.models import (
    AgentDefinitionData,
    BaseToolData,
    CollectionSpec,
    CombinedSurfaceData,
    CombinedSurfaceKnowledgeData,
    GraphRagBasicSearchParams,
    GraphRagDriftSearchParams,
    GraphRagGlobalSearchParams,
    GraphRagLocalSearchParams,
    GraphRagSearchConfig,
    NaiveRagSearchConfig,
    PythonCodeToolData,
    S3FileSpec,
    SearchConfigEntry,
)
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.models.graph_models import StorageFile
from tables.models.knowledge_models.collection_models import SourceCollection
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.services.converter_service import ConverterService, secret_names_prefetch
from tables.services.machine_file_access.file_access_entries import (
    CompiledFileAccess,
    entry_path,
    register_storage_access,
)
from tables.services.machine_file_access.file_access_resolution import (
    intersect,
    resolve_surfaces,
    to_entries,
)
from tables.services.machine_file_access.flow_files import FlowFilesOfRun
from tables.services.machine_file_access.rows import _rows_naming_files
from tables.services.rag_lookup_service import RagLookupService
from tools.models import McpTool, PythonCodeTool


class _SurfaceResources(NamedTuple):
    """What a node's combined surface hands its agent: tools, files, and the tools' account."""

    tools: list[BaseToolData]
    s3_files: list[S3FileSpec]
    storage_access_key: str | None


class BaseNodePayloadService:
    """Shared helpers for building node payloads consumed by the agent service.

    Owns agent-definition hydration and the tool/collection/s3 resource-pool
    derivation from a node's combined surface. Node-type-specific payload
    services subclass this and add only their own assembly logic.
    """

    def __init__(self, converter_service: ConverterService):
        self.converter_service = converter_service

    def _build_agent_definition_data(
        self,
        agent_definition: AgentDefinition | None,
        *,
        default_model_resolver: OrgDefaultModelResolver,
    ) -> AgentDefinitionData | None:
        """Return the agent's payload with its LLM resolved for this run.

        Args:
            default_model_resolver: The session's resolver of the flow organization's
                defaults. An agent that uses the organization default runs on its current
                agent default. An agent of another organization never takes that
                organization's default, and an organization without one leaves the agent
                without an LLM: the run fails as it does for an agent without a model.
        """
        if agent_definition is None:
            return None

        agent_definition.fill_with_defaults()
        llm_config = agent_definition.resolve_llm_config(
            default_model_resolver, org_id=agent_definition.org_id
        )
        fallback_llm, fallback_llm_warning = self.converter_service.convert_fallback_llm_config(
            agent_definition.fallback_llm_config,
            org_id=agent_definition.org_id,
            owner=f"AgentDefinition {agent_definition.pk}",
        )

        return AgentDefinitionData(
            id=agent_definition.id,
            name=agent_definition.name,
            description=agent_definition.description,
            instructions=agent_definition.instructions,
            llm_config_id=llm_config.pk if llm_config is not None else None,
            max_iter=agent_definition.max_iter,
            max_rpm=agent_definition.max_rpm,
            max_execution_time=agent_definition.max_execution_time,
            max_retry_limit=agent_definition.max_retry_limit,
            default_temperature=agent_definition.default_temperature,
            max_tool_calls=agent_definition.max_tool_calls,
            tool_timeout=agent_definition.tool_timeout,
            max_consecutive_failures=agent_definition.max_consecutive_failures,
            schema_max_retries=agent_definition.schema_max_retries,
            llm=self.converter_service.convert_llm_config_to_pydantic(llm_config),
            fallback_llm_config_id=agent_definition.fallback_llm_config_id,
            fallback_llm=fallback_llm,
            fallback_llm_warning=fallback_llm_warning,
        )

    def _build_surface_resources(
        self,
        combined_surface: CombinedSurfaceData,
        graph_id: int | None,
        session_id: int | None,
        org_id: int | None,
        storage_access_by_key: dict[str, list[StorageAccessEntry]] | None,
        flow_files: FlowFilesOfRun | None = None,
    ) -> _SurfaceResources:
        """Build the node's tools and file pool, all from its combined surface.

        Each surface's rows are resolved alone, then merged (`resolve_surfaces`); in a flow
        (`graph_id`) the node gets that only where the flow's Flow files allow too
        (`intersect`). Only rows of live files of the node's organization count. The
        node's python tools that use storage run with exactly that file access, as one
        account; the node gets the key of that account, recorded in
        `storage_access_by_key`, only when one of its tools uses storage. The file pool
        names what that access holds. Resolution runs in memory: the files of the
        surfaces' rows and of the flow's rows are read in one query.

        Args:
            flow_files: The run's read of the flow's Flow files, shared by its nodes;
                read for this node alone when omitted.
        """
        if flow_files is None and graph_id is not None:
            flow_files = FlowFilesOfRun(graph_id)
        storage_items_by_surface = [
            [item.model_dump() for item in items]
            for items in combined_surface.storage_items_by_surface
        ]
        surface_file_ids = {
            item["storage_file"] for items in storage_items_by_surface for item in items
        }
        # Without a surface row nothing is allowed, so no file is read. The flow's files
        # are read with the surfaces' so the file pool names a Flow files row too.
        flow_file_ids = (
            set(flow_files.columns_by_file_id)
            if surface_file_ids and flow_files is not None
            else set()
        )
        storage_files_by_id = StorageFile.objects.filter(
            pk__in=surface_file_ids | flow_file_ids, org_id=org_id
        ).in_bulk()
        access = resolve_surfaces(
            _rows_naming_files(items, storage_files_by_id) for items in storage_items_by_surface
        )
        if flow_files is not None:
            access = intersect(access, flow_files.access)
        storage_access = to_entries(access)
        tools = self._build_tool_pool(
            combined_surface, graph_id, session_id, storage_access, org_id=org_id
        )
        tools_use_storage = any(
            isinstance(tool.data, PythonCodeToolData)
            and tool.data.python_code.storage_access_key is not None
            for tool in tools
        )
        return _SurfaceResources(
            tools=tools,
            s3_files=self._build_s3_pool(storage_access, storage_files_by_id.values()),
            storage_access_key=(
                register_storage_access(storage_access, storage_access_by_key)
                if tools_use_storage
                else None
            ),
        )

    def _build_tool_pool(
        self,
        combined_surface: CombinedSurfaceData,
        graph_id: int | None,
        session_id: int | None,
        storage_access: CompiledFileAccess,
        org_id: int | None = None,
    ) -> list[BaseToolData]:
        """Convert the surface's allowed python and MCP tools into tool payloads.

        `org_id` must be the `Graph.org_id` read from the graph row: it becomes the
        `X-Organization-Id` header of sandbox callback tools. When None, the
        converter reads it from `graph_id` itself.
        """
        connections = [entry for entry in combined_surface.python_tools if entry.mode == "allow"]
        allowed_mcp_tool_ids = [
            entry.mcp_tool for entry in combined_surface.mcp_tools if entry.mode == "allow"
        ]

        tools: list[BaseToolData] = []

        python_tools_by_id = {
            python_tool.pk: python_tool
            for python_tool in PythonCodeTool.objects.filter(
                pk__in={connection.python_tool for connection in connections}
            )
            .select_related("python_code__venv")
            .prefetch_related(secret_names_prefetch("python_code__secrets"))
        }
        # One payload per connection: a tool connected twice runs twice, each with its settings.
        for connection in connections:
            python_tool = python_tools_by_id.get(connection.python_tool)
            if python_tool is None:
                continue
            tools.append(
                self.converter_service.convert_tool_to_base_tool_pydantic(
                    python_tool,
                    graph_id=graph_id,
                    session_id=session_id,
                    storage_access=storage_access,
                    storage_org_prefix_override=self.converter_service.storage_prefix_for_org(
                        org_id
                    ),
                    org_id_override=org_id,
                    connection=connection,
                )
            )

        for mcp_tool in McpTool.objects.filter(pk__in=allowed_mcp_tool_ids):
            tools.append(self.converter_service.convert_tool_to_base_tool_pydantic(mcp_tool))

        return tools

    @staticmethod
    def _build_s3_pool(
        storage_access: CompiledFileAccess, storage_files: Iterable[StorageFile]
    ) -> list[S3FileSpec]:
        """Describe to the agent each file and folder its file access names, closed ones included.

        The list is the access the node's storage account enforces, so the agent is never
        told of an action its credential refuses. An action an entry allows reads allow,
        one it closes reads deny: a closed entry (a file or folder closed inside an allowed
        folder) is what lets the agent's manifest state the refusal there.

        Args:
            storage_files: The files of the rows the access was resolved from; every
                entry names one of them.
        """
        files_by_path = {
            entry_path(storage_file.path, storage_file.item_type): storage_file
            for storage_file in storage_files
        }
        return [
            S3FileSpec(
                id=storage_file.pk,
                path=storage_file.path,
                metadata={
                    "name": storage_file.name,
                    "item_type": storage_file.item_type,
                    "size": storage_file.size,
                    "flags": {
                        flag.field_name: _flag_of(entry, flag.storage_action)
                        for flag in FILE_ACCESS_FLAGS
                    },
                },
            )
            for entry in storage_access.entries
            if (storage_file := files_by_path.get(entry.path)) is not None
        ]

    def _build_collection_pool(self, combined_surface: CombinedSurfaceData) -> list[CollectionSpec]:
        collections: list[CollectionSpec] = []

        for knowledge in combined_surface.knowledge:
            collection_spec = self._build_collection_spec(knowledge)
            if collection_spec is not None:
                collections.append(collection_spec)

        return collections

    def _build_collection_spec(
        self, knowledge: CombinedSurfaceKnowledgeData
    ) -> CollectionSpec | None:
        collection_id = knowledge.collection
        search_configs = self._build_search_config_entries(collection_id, knowledge)
        if not search_configs:
            logger.warning(
                "Collection {} has no usable RAG search config, skipping.",
                collection_id,
            )
            return None

        collection = SourceCollection.objects.filter(pk=collection_id).first()
        if collection is None:
            logger.warning("SourceCollection {} not found, skipping.", collection_id)
            return None

        return CollectionSpec(
            unique_name=f"collection:{collection_id}",
            collection_id=collection_id,
            name=collection.collection_name,
            description=collection.description or None,
            search_configs=search_configs,
        )

    def _build_search_config_entries(
        self, collection_id: int, knowledge: CombinedSurfaceKnowledgeData
    ) -> list[SearchConfigEntry]:
        entries: list[SearchConfigEntry] = []

        if knowledge.naive_search_config is not None:
            entry = self._build_naive_search_config_entry(
                collection_id, knowledge.naive_search_config
            )
            if entry is not None:
                entries.append(entry)

        if (
            knowledge.graph_basic_search_config is not None
            or knowledge.graph_local_search_config is not None
            or knowledge.graph_global_search_config is not None
            or knowledge.graph_drift_search_config is not None
        ):
            entries.extend(self._build_graph_search_config_entries(collection_id, knowledge))

        return entries

    def _build_naive_search_config_entry(
        self, collection_id: int, naive_config
    ) -> SearchConfigEntry | None:
        naive_rag = RagLookupService.searchable_rag(
            NaiveRag, collection_id, pk_field="naive_rag_id"
        )
        if naive_rag is None:
            logger.warning(
                "No searchable NaiveRag for collection {}, skipping naive search config.",
                collection_id,
            )
            return None

        if naive_rag.embedder is None:
            logger.warning("NaiveRag {} has no embedder configured, skipping.", naive_rag.pk)
            return None

        return SearchConfigEntry(
            rag_id=naive_rag.naive_rag_id,
            rag_type="naive",
            search_config=NaiveRagSearchConfig(
                search_limit=naive_config.search_limit,
                similarity_threshold=float(naive_config.similarity_threshold),
            ),
            embedder=self.converter_service.convert_embedding_config_to_pydantic(
                naive_rag.embedder
            ),
        )

    def _build_graph_search_config_entries(
        self, collection_id: int, knowledge: CombinedSurfaceKnowledgeData
    ) -> list[SearchConfigEntry]:
        graph_rag = RagLookupService.searchable_rag(
            GraphRag, collection_id, pk_field="graph_rag_id"
        )
        if graph_rag is None:
            logger.warning(
                "No searchable GraphRag for collection {}, skipping graph search config.",
                collection_id,
            )
            return []

        if graph_rag.embedder is None:
            logger.warning("GraphRag {} has no embedder configured, skipping.", graph_rag.pk)
            return []

        embedder = self.converter_service.convert_embedding_config_to_pydantic(graph_rag.embedder)
        llm = self.converter_service.convert_llm_config_to_pydantic(graph_rag.llm)
        entries: list[SearchConfigEntry] = []

        basic_config = knowledge.graph_basic_search_config
        if basic_config is not None:
            entries.append(
                SearchConfigEntry(
                    rag_id=graph_rag.graph_rag_id,
                    rag_type="graph",
                    search_config=GraphRagSearchConfig(
                        search_params=GraphRagBasicSearchParams(
                            prompt=basic_config.prompt,
                            k=basic_config.k,
                            max_context_tokens=basic_config.max_context_tokens,
                        )
                    ),
                    embedder=embedder,
                    llm=llm,
                )
            )

        local_config = knowledge.graph_local_search_config
        if local_config is not None:
            entries.append(
                SearchConfigEntry(
                    rag_id=graph_rag.graph_rag_id,
                    rag_type="graph",
                    search_config=GraphRagSearchConfig(
                        search_params=GraphRagLocalSearchParams(
                            prompt=local_config.prompt,
                            text_unit_prop=local_config.text_unit_prop,
                            community_prop=local_config.community_prop,
                            conversation_history_max_turns=local_config.conversation_history_max_turns,
                            top_k_entities=local_config.top_k_entities,
                            top_k_relationships=local_config.top_k_relationships,
                            max_context_tokens=local_config.max_context_tokens,
                        )
                    ),
                    embedder=embedder,
                    llm=llm,
                )
            )

        global_config = knowledge.graph_global_search_config
        if global_config is not None:
            entries.append(
                SearchConfigEntry(
                    rag_id=graph_rag.graph_rag_id,
                    rag_type="graph",
                    search_config=GraphRagSearchConfig(
                        search_params=GraphRagGlobalSearchParams(**global_config.model_dump())
                    ),
                    embedder=embedder,
                    llm=llm,
                )
            )

        drift_config = knowledge.graph_drift_search_config
        if drift_config is not None:
            entries.append(
                SearchConfigEntry(
                    rag_id=graph_rag.graph_rag_id,
                    rag_type="graph",
                    search_config=GraphRagSearchConfig(
                        search_params=GraphRagDriftSearchParams(**drift_config.model_dump())
                    ),
                    embedder=embedder,
                    llm=llm,
                )
            )

        return entries


def _flag_of(entry: StorageAccessEntry, action: StorageAction) -> str:
    """The flag the agent is told for `action` on an entry's path: deny, allow or unset."""
    if action in entry.denied_actions:
        return StorageAccess.DENY.value
    return (StorageAccess.ALLOW if action in entry.allowed_actions else StorageAccess.UNSET).value
