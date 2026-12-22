"""
Tests for passing TaskNode into the crew session payload with combined surfaces.

Covers:
- NodeSurfaceService.build_combined_surface (catalog + inline surface combination)
- SessionManagerService.create_session_data TaskNode conversion end-to-end
- Cross-service round-trip parseability (SessionData -> JSON -> SessionData)
"""

from __future__ import annotations


import pytest

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from agents.exceptions import SurfaceValidationError
from agents.models import (
    AgentDefinition,
    Surface,
    SurfaceGraphBasicSearchConfig,
    SurfaceGraphLocalSearchConfig,
    SurfaceMcpTool,
)
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfaceStorageItem,
    SurfaceNaiveSearchConfig,
    SurfaceKnowledge,
    SurfacePythonTool,
    SurfaceStorageItem,
    ToolMode,
)
from tables.models.graph_models import (
    Edge,
    Graph,
    GraphStorageFile,
    StartNode,
    StorageFile,
    SubGraphNode,
    TaskNode,
)
from tables.models.knowledge_models.collection_models import (
    BaseRagType,
    SourceCollection,
)
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from ai_models.models import LLMConfig
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCode, PythonCodeTool
from rbac.models import Organization
from tables.models.session_models import Session
from agents.services.node_surface_service import NodeSurfaceService
from tables.services.converter_service import ConverterService
from tables.services.rag_lookup_service import RagLookupService
from tables.services.session_manager_service import SessionManagerService
from tables.services.task_node_payload_service import TaskNodePayloadService
from tests.knowledge_index import index_graph_rag, index_naive_rag
from src.shared.models import (
    GraphData,
    SessionData,
)


@pytest.fixture
def org(db):
    from tables.constants.organization_constants import DEFAULT_ORGANIZATION_NAME

    return Organization.objects.get_or_create(name=DEFAULT_ORGANIZATION_NAME)[0]


@pytest.fixture
def graph(db, org):
    return Graph.objects.create(name="task-node-payload-graph", org=org)


@pytest.fixture
def agent(db, org):
    return AgentDefinition.objects.create(
        org=org,
        name="task-node-payload-agent",
        instruction_list=[{"name": "Instruction_1.md", "content": "do things"}],
    )


@pytest.fixture
def surface_a(db, org):
    return Surface.objects.create(
        org=org,
        name="task-node-payload-surface-a",
        instructions="be concise",
    )


@pytest.fixture
def surface_b(db, org):
    return Surface.objects.create(
        org=org,
        name="task-node-payload-surface-b",
        instructions="use bullet points",
    )


@pytest.fixture
def py_tool(db):
    code = PythonCode.objects.create(code="def main(): pass")
    return PythonCodeTool.objects.create(
        name="task-node-payload-py-tool", description="test", python_code=code
    )


@pytest.fixture
def storage_file(db, org):
    return StorageFile.objects.create(
        org=org, name="task-node-payload-file", path="task-node-payload/a.txt"
    )


@pytest.fixture
def storage_py_tool(db):
    code = PythonCode.objects.create(code="def main(): pass")
    return PythonCodeTool.objects.create(
        name="task-node-payload-storage-py-tool",
        description="test",
        python_code=code,
        use_storage=True,
    )


@pytest.fixture
def mcp_tool(db, org):
    return McpTool.objects.create(
        org=org,
        name="task-node-payload-mcp-tool",
        transport="https://example.com/mcp",
        tool_name="search",
    )


@pytest.fixture
def task_node(graph):
    return TaskNode.objects.create(graph=graph, node_name="task-node-payload")


def graph_data_for_run(graph) -> GraphData:
    """The GraphData crew receives when a session of `graph` is run."""
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING, variables={})
    return SessionManagerService().create_session_data(
        session, start_node=graph.start_node_list.first()
    ).graph


def session_folder(graph) -> str:
    """Every run may also use its own session folder, whatever the surface grants."""
    return f"sessions/{Session.objects.filter(graph=graph).latest('pk').pk}/"


def graph_data_as_subflow(graph) -> GraphData:
    """The GraphData crew receives for `graph` when another flow runs it as a subflow."""
    parent = Graph.objects.create(name=f"{graph.name}-parent", org=graph.org)
    subflow_node = SubGraphNode.objects.create(graph=parent, subgraph=graph, node_name="subflow")
    start_node = StartNode.objects.create(graph=parent, variables={})
    Edge.objects.create(graph=parent, start_node_id=start_node.id, end_node_id=subflow_node.id)
    session = Session.objects.create(graph=parent, status=Session.SessionStatus.PENDING, variables={})
    (subflow,) = SessionManagerService().create_session_data(
        session, start_node=start_node
    ).unique_subgraph_list
    return subflow.data


def wire_entrypoint(graph, task_node):
    start_node = StartNode.objects.create(graph=graph, variables={})
    Edge.objects.create(
        graph=graph, start_node_id=start_node.id, end_node_id=task_node.id
    )


class TestNodeSurfaceService:
    @pytest.mark.django_db
    def test_catalog_and_inline_conflicting_storage_deny_wins_instructions_ordered(
        self, task_node, surface_a, storage_file
    ):
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_view="allow"
        )
        task_node.surface_list.set([surface_a])
        inline_surface = InlineSurface.objects.create(
            task_node=task_node, instructions="inline instructions"
        )
        InlineSurfaceStorageItem.objects.create(
            inline_surface=inline_surface, storage_file=storage_file, can_view="deny"
        )

        combined = NodeSurfaceService.build_combined_surface(task_node)

        assert combined["instructions"] == "be concise\n\ninline instructions"
        items_by_id = {i["storage_file"]: i for i in combined["storage_items"]}
        assert items_by_id[storage_file.pk]["can_view"] == "deny"

class TestDefaultAgentDefinitionConfigSeededDefaults:
    @pytest.mark.django_db
    def test_null_default_temperature_falls_back_to_seeded_default(
        self, graph, task_node, agent
    ):
        agent.default_temperature = None
        agent.save()
        task_node.agent_definition = agent
        task_node.save()
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        agent_data = graph_data.task_node_list[0].agent_definition
        assert agent_data.default_temperature == 0.7
        assert agent_data.max_iter == 15
        assert agent_data.max_rpm == 30
        assert agent_data.max_execution_time == 600
        assert agent_data.max_retry_limit == 3
        assert agent_data.schema_max_retries == 2
        assert agent_data.max_tool_calls == 15
        assert agent_data.tool_timeout == 300
        assert agent_data.max_consecutive_failures == 3

    @pytest.mark.django_db
    def test_explicit_exec_fields_are_not_overridden_by_seeded_defaults(
        self, graph, task_node, agent
    ):
        agent.max_iter = 42
        agent.max_rpm = 42
        agent.max_execution_time = 120
        agent.max_retry_limit = 7
        agent.default_temperature = 0.2
        agent.schema_max_retries = 9
        agent.max_tool_calls = 7
        agent.tool_timeout = 45
        agent.max_consecutive_failures = 2
        agent.save()
        task_node.agent_definition = agent
        task_node.save()
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        agent_data = graph_data.task_node_list[0].agent_definition
        assert agent_data.max_iter == 42
        assert agent_data.max_rpm == 42
        assert agent_data.max_execution_time == 120
        assert agent_data.max_retry_limit == 7
        assert agent_data.default_temperature == 0.2
        assert agent_data.schema_max_retries == 9
        assert agent_data.max_tool_calls == 7
        assert agent_data.tool_timeout == 45
        assert agent_data.max_consecutive_failures == 2


class TestSessionDataRoundTrip:
    @pytest.mark.django_db
    def test_task_node_list_survives_json_round_trip(
        self, graph, task_node, agent, surface_a, py_tool
    ):
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=py_tool, mode=ToolMode.ALLOW
        )
        task_node.agent_definition = agent
        task_node.instructions = "round trip"
        task_node.input_map = {"topic": "variables.topic"}
        task_node.save()
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)
        session_data = SessionData(id=1, org_id=1, audit_retention_days=0, graph=graph_data)

        parsed = SessionData.model_validate_json(session_data.model_dump_json())

        assert len(parsed.graph.task_node_list) == 1
        assert parsed.graph.task_node_list[0].instructions == "round trip"
        assert parsed.graph.task_node_list[0].agent_definition.id == agent.pk
        assert parsed.graph.task_node_list[0].input_map == {"topic": "variables.topic"}
        assert [tool.unique_name for tool in parsed.graph.task_node_list[0].tools] == [
            f"python-code-tool:{py_tool.pk}"
        ]


class TestSurfaceValidationErrorPropagation:
    @pytest.mark.django_db
    def test_conflicting_rag_configs_across_surfaces_raise(
        self, graph, task_node, surface_a, surface_b, org
    ):
        collection = SourceCollection.objects.create(
            org=org, collection_name="task-node-payload-conflict-collection"
        )
        BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.NAIVE, source_collection=collection
        )

        knowledge_a = SurfaceKnowledge.objects.create(
            surface=surface_a, collection=collection
        )
        SurfaceNaiveSearchConfig.objects.create(
            surface_knowledge=knowledge_a, search_limit=5, similarity_threshold="0.30"
        )
        knowledge_b = SurfaceKnowledge.objects.create(
            surface=surface_b, collection=collection
        )
        SurfaceNaiveSearchConfig.objects.create(
            surface_knowledge=knowledge_b, search_limit=10, similarity_threshold="0.50"
        )
        task_node.surface_list.set([surface_a, surface_b])
        wire_entrypoint(graph, task_node)

        with pytest.raises(SurfaceValidationError):
            graph_data_for_run(graph)


class TestAgentDefinitionLLMHydration:
    @pytest.mark.django_db
    def test_agent_llm_hydrated(
        self, graph, task_node, agent, llm_config
    ):
        agent.llm_config = llm_config
        agent.save()
        task_node.agent_definition = agent
        task_node.save()
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert task_data.agent_definition.llm is not None
        assert task_data.agent_definition.llm.provider == "openai"
        assert task_data.agent_definition.llm.config.model == llm_config.model.name
        assert (
            task_data.agent_definition.llm.config.api_key_secret_id
            == llm_config.api_key_secret_id
        )
        assert task_data.agent_definition.llm_config_id == llm_config.pk


def _remove_provider(config):
    config.model.llm_provider = None
    config.model.save()


def _set_unaccepted_temperature(config):
    config.parameters = {"temperature": 5}
    config.save()


def _corrupt_secret(config):
    secret = config.api_key_secret
    secret.value = "not-a-ciphertext"
    secret.save()


def _bin_secret(config):
    from django.utils import timezone

    from tables.models import Secret

    Secret.all_objects.filter(pk=config.api_key_secret_id).update(
        active=False, soft_deleted_at=timezone.now()
    )


class TestAgentDefinitionFallbackLLM:
    @pytest.fixture
    def fallback_config(self, db, org, gpt_35_llm):
        from tests.fixtures import _make_secret

        return LLMConfig.objects.create(
            custom_name="Key B",
            model=gpt_35_llm,
            org=org,
            api_key_secret=_make_secret(org, "fallback-key", "sk-plaintext-fallback"),
        )

    @pytest.fixture
    def agent_with_fallback(self, agent, llm_config, fallback_config):
        agent.llm_config = llm_config
        agent.fallback_llm_config = fallback_config
        agent.save()
        return agent

    @staticmethod
    def agent_data_for_run(graph, task_node, agent):
        task_node.agent_definition = agent
        task_node.save()
        wire_entrypoint(graph, task_node)
        return graph_data_for_run(graph).task_node_list[0].agent_definition

    @pytest.mark.django_db
    def test_payload_carries_fallback(
        self, graph, task_node, agent_with_fallback, fallback_config
    ):
        data = self.agent_data_for_run(graph, task_node, agent_with_fallback)

        assert data.fallback_llm_config_id == fallback_config.pk
        assert data.fallback_llm.provider == "openai"
        assert data.fallback_llm.config.model == "gpt-3.5-turbo"
        assert data.fallback_llm.config.custom_name == "Key B"
        assert data.fallback_llm.config.api_key_secret_id == fallback_config.api_key_secret_id
        assert data.fallback_llm_warning is None

    @pytest.mark.django_db
    def test_payload_never_holds_the_fallback_key_in_plaintext(
        self, graph, task_node, agent_with_fallback
    ):
        data = self.agent_data_for_run(graph, task_node, agent_with_fallback)

        assert "sk-plaintext-fallback" not in data.model_dump_json()

    @pytest.mark.django_db
    def test_blocked_fallback_is_dropped_with_warning(
        self, graph, task_node, agent_with_fallback, org
    ):
        from ai_models.models import OrganizationModelPolicy

        # The primary's gpt-4o stays allowed; the fallback's gpt-3.5-turbo is not.
        OrganizationModelPolicy.objects.create(
            org=org, enabled_llm_models=[{"provider": "openai", "model": "gpt-4o"}]
        )

        data = self.agent_data_for_run(graph, task_node, agent_with_fallback)

        assert data.fallback_llm is None
        assert data.fallback_llm_warning == (
            'Fallback LLM config "Key B" is unavailable (ModelNotAllowedError)'
            " and was skipped."
        )
        assert data.llm is not None

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        ("break_fallback", "reason"),
        [
            pytest.param(_remove_provider, "ConfigProviderMissingError", id="deleted-provider"),
            pytest.param(_set_unaccepted_temperature, "ConfigNeedsReviewError", id="needs-review"),
            pytest.param(_corrupt_secret, "SecretResolutionError", id="undecryptable-secret"),
            pytest.param(_bin_secret, "SecretResolutionError", id="binned-secret"),
        ],
    )
    def test_an_unusable_fallback_is_dropped_with_a_warning_and_the_run_goes_on(
        self, graph, task_node, agent_with_fallback, fallback_config, break_fallback, reason
    ):
        break_fallback(fallback_config)

        data = self.agent_data_for_run(graph, task_node, agent_with_fallback)

        assert data.fallback_llm is None
        assert reason in data.fallback_llm_warning
        assert data.llm is not None
        assert "not-a-ciphertext" not in data.model_dump_json()

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        ("break_primary", "error_name"),
        [
            pytest.param(_remove_provider, "ConfigProviderMissingError", id="deleted-provider"),
            pytest.param(_set_unaccepted_temperature, "ConfigNeedsReviewError", id="needs-review"),
        ],
    )
    def test_an_unusable_primary_refuses_the_run_even_with_a_fallback(
        self, graph, task_node, agent_with_fallback, llm_config, break_primary, error_name
    ):
        from tables import exceptions

        break_primary(llm_config)

        with pytest.raises(getattr(exceptions, error_name)):
            self.agent_data_for_run(graph, task_node, agent_with_fallback)


class TestToolPool:
    @pytest.mark.django_db
    def test_allow_python_tool_included_with_args_schema(
        self, graph, task_node, surface_a, py_tool
    ):
        py_tool.variables = [
            {
                "name": "query",
                "type": "string",
                "description": "search text",
                "default_value": None,
                "input_type": "agent_input",
                "required": True,
            },
            {
                "name": "api_key",
                "type": "string",
                "description": "",
                "default_value": None,
                "input_type": "user_input",
                "required": True,
            },
        ]
        py_tool.save()
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert len(task_data.tools) == 1
        tool = task_data.tools[0]
        assert tool.unique_name == f"python-code-tool:{py_tool.pk}"
        assert "query" in tool.data.args_schema.properties
        assert "api_key" not in tool.data.args_schema.properties
        assert tool.data.args_schema.required == ["query"]

    @pytest.mark.django_db
    def test_deny_wins_over_allow_excludes_tool(
        self, graph, task_node, surface_a, surface_b, py_tool
    ):
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=py_tool, mode=ToolMode.ALLOW
        )
        SurfacePythonTool.objects.create(
            surface=surface_b, python_tool=py_tool, mode=ToolMode.DENY
        )
        task_node.surface_list.set([surface_a, surface_b])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert task_data.tools == []

    @pytest.mark.django_db
    def test_allow_mcp_tool_included(self, graph, task_node, surface_a, mcp_tool):
        SurfaceMcpTool.objects.create(
            surface=surface_a, mcp_tool=mcp_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert len(task_data.tools) == 1
        assert task_data.tools[0].unique_name == f"mcp-tool:{mcp_tool.pk}"


class TestS3Pool:
    @pytest.mark.django_db
    def test_allow_view_flag_included_with_flags_metadata(
        self, graph, task_node, surface_a, storage_file
    ):
        GraphStorageFile.objects.create(graph=graph, storage_file=storage_file)
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_view="allow"
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert len(task_data.s3_files) == 1
        s3_file = task_data.s3_files[0]
        assert s3_file.id == storage_file.pk
        assert s3_file.path == storage_file.path
        assert s3_file.metadata["flags"]["can_view"] == "allow"
        assert s3_file.metadata["flags"]["can_list"] == "unset"

    @pytest.mark.django_db
    def test_all_unset_or_deny_only_excluded(
        self, graph, task_node, surface_a, storage_file
    ):
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_edit="deny"
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert task_data.s3_files == []


class TestCollectionPool:
    @pytest.mark.django_db
    def test_naive_collection_hydrated_with_rag_id_and_embedder(
        self, graph, task_node, surface_a, embedding_config, org
    ):
        collection = SourceCollection.objects.create(
            org=org,
            collection_name="task-node-payload-naive-collection",
            description="Product FAQ knowledge base.",
        )
        base_rag_type = BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.NAIVE, source_collection=collection
        )
        naive_rag = NaiveRag.objects.create(
            base_rag_type=base_rag_type,
            embedder=embedding_config,
            rag_status=NaiveRag.NaiveRagStatus.COMPLETED,
        )
        index_naive_rag(naive_rag)
        knowledge = SurfaceKnowledge.objects.create(
            surface=surface_a, collection=collection
        )
        SurfaceNaiveSearchConfig.objects.create(
            surface_knowledge=knowledge, search_limit=5, similarity_threshold="0.35"
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert len(task_data.collections) == 1
        collection_spec = task_data.collections[0]
        assert collection_spec.unique_name == f"collection:{collection.pk}"
        assert collection_spec.description == "Product FAQ knowledge base."
        assert len(collection_spec.search_configs) == 1
        entry = collection_spec.search_configs[0]
        assert entry.rag_id == naive_rag.naive_rag_id
        assert entry.rag_type == "naive"
        assert entry.search_config.search_limit == 5
        assert entry.search_config.similarity_threshold == pytest.approx(0.35)
        assert entry.embedder is not None

    @pytest.mark.django_db
    def test_graph_basic_and_local_share_rag_id_with_search_method(
        self, graph, task_node, surface_a, embedding_config, org
    ):
        collection = SourceCollection.objects.create(
            org=org, collection_name="task-node-payload-graph-collection"
        )
        base_rag_type = BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.GRAPH, source_collection=collection
        )
        graph_rag = GraphRag.objects.create(
            base_rag_type=base_rag_type,
            embedder=embedding_config,
            rag_status=GraphRag.GraphRagStatus.COMPLETED,
        )
        index_graph_rag(graph_rag)
        knowledge = SurfaceKnowledge.objects.create(
            surface=surface_a, collection=collection
        )
        SurfaceGraphBasicSearchConfig.objects.create(
            surface_knowledge=knowledge, prompt="basic prompt", k=7
        )
        SurfaceGraphLocalSearchConfig.objects.create(
            surface_knowledge=knowledge, prompt="local prompt", top_k_entities=4
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert len(task_data.collections) == 1
        entries = task_data.collections[0].search_configs
        assert len(entries) == 2
        assert {e.rag_id for e in entries} == {graph_rag.graph_rag_id}
        assert {e.rag_type for e in entries} == {"graph"}
        search_methods = {e.search_config.search_params.search_method for e in entries}
        assert search_methods == {"basic", "local"}

    @pytest.mark.django_db
    def test_indexed_naive_rag_without_embedder_is_left_out_of_the_payload(
        self, graph, task_node, surface_a, org
    ):
        # Indexed, so only the missing embedder keeps the run from searching it.
        collection = SourceCollection.objects.create(
            org=org, collection_name="task-node-payload-no-embedder-collection"
        )
        naive_rag = _rag_with_index(
            collection, "naive", NaiveRag.NaiveRagStatus.COMPLETED, "vector", embedder=None
        )
        assert RagLookupService.searchable_rag(NaiveRag, collection.pk, "naive_rag_id") == naive_rag
        _search_collection(surface_a, collection, "naive")
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert task_data.collections == []

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        ("rag_type", "rag_status", "index", "is_searched"),
        [
            # Naive: a live embedding with a vector is the index, whatever the status.
            ("naive", "completed", "vector", True),
            ("naive", "failed", "vector", True),
            ("naive", "outdated", "vector", True),
            ("naive", "completed", None, False),
            ("naive", "completed", "null-vector", False),
            ("naive", "completed", "binned", False),
            # Graph: `processed_at IS NOT NULL` is the sole marker of a usable index — it
            # is stamped only when a run finishes successfully, and a failed or cancelled
            # rebuild runs in the other slot so the earlier stamp (and its index) stay.
            ("graph", "completed", "processed_at", True),
            ("graph", "failed", "processed_at", True),
            ("graph", "cancelled", "processed_at", True),
            ("graph", "processing", "processed_at", True),
            ("graph", "new", "processed_at", True),
            ("graph", "completed", None, False),
            ("graph", "failed", None, False),
        ],
    )
    def test_collection_is_searched_only_through_a_rag_with_a_usable_index(
        self,
        graph,
        task_node,
        surface_a,
        embedding_config,
        org,
        rag_type,
        rag_status,
        index,
        is_searched,
    ):
        collection = SourceCollection.objects.create(
            org=org, collection_name="task-node-payload-index-collection"
        )
        rag = _rag_with_index(collection, rag_type, rag_status, index, embedder=embedding_config)
        _search_collection(surface_a, collection, rag_type)
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        searched_rag_ids = {
            entry.rag_id
            for collection_spec in graph_data.task_node_list[0].collections
            for entry in collection_spec.search_configs
        }
        assert searched_rag_ids == ({rag.pk} if is_searched else set())

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        ("older", "newer", "searched"),
        [
            # Among RAGs with a usable index a completed one wins, then the newest.
            (("completed", "vector"), ("processing", "vector"), "older"),
            (("failed", "vector"), ("outdated", "vector"), "newer"),
            # A usable index wins over a completed status.
            (("failed", "vector"), ("completed", None), "older"),
            (("completed", None), ("failed", "vector"), "newer"),
            # No RAG with a usable index: the collection is not searched.
            (("failed", None), ("processing", None), None),
        ],
    )
    def test_collection_with_two_rags_is_searched_through_the_best_indexed_one(
        self, graph, task_node, surface_a, embedding_config, org, older, newer, searched
    ):
        collection = SourceCollection.objects.create(
            org=org, collection_name="task-node-payload-two-rags-collection"
        )
        rags = {
            "older": _rag_with_index(collection, "naive", *older, embedder=embedding_config),
            "newer": _rag_with_index(collection, "naive", *newer, embedder=embedding_config),
        }
        _search_collection(surface_a, collection, "naive")
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        searched_rag_ids = [
            entry.rag_id
            for collection_spec in graph_data.task_node_list[0].collections
            for entry in collection_spec.search_configs
        ]
        assert searched_rag_ids == ([rags[searched].pk] if searched else [])


def _rag_with_index(collection, rag_type: str, rag_status: str, index: str | None, *, embedder):
    """A RAG of the collection with the given kind of stored index (None: no index)."""
    if rag_type == "naive":
        base_rag_type = BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.NAIVE, source_collection=collection
        )
        rag = NaiveRag.objects.create(
            base_rag_type=base_rag_type, embedder=embedder, rag_status=rag_status
        )
        if index == "vector":
            index_naive_rag(rag)
        elif index == "null-vector":
            index_naive_rag(rag, vector=None)
        elif index == "binned":
            index_naive_rag(rag, binned=True)
        return rag
    base_rag_type = BaseRagType.objects.create(
        rag_type=BaseRagType.RagType.GRAPH, source_collection=collection
    )
    rag = GraphRag.objects.create(
        base_rag_type=base_rag_type, embedder=embedder, rag_status=rag_status
    )
    if index == "processed_at":
        index_graph_rag(rag)
    return rag


def _search_collection(surface, collection, rag_type: str) -> None:
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    if rag_type == "naive":
        SurfaceNaiveSearchConfig.objects.create(
            surface_knowledge=knowledge, search_limit=3, similarity_threshold="0.20"
        )
    else:
        SurfaceGraphBasicSearchConfig.objects.create(surface_knowledge=knowledge)


class TestStorageToolAllowedPathsScopedToSurface:
    """storage_allowed_paths baked into a use_storage python tool must come from
    the node's SURFACE storage items, not from every GraphStorageFile attached
    to the graph."""

    @pytest.mark.django_db
    def test_graph_file_not_granted_by_surface_is_excluded(
        self, graph, task_node, surface_a, storage_file, storage_py_tool
    ):
        GraphStorageFile.objects.create(graph=graph, storage_file=storage_file)
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=storage_py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        tool = task_data.tools[0]
        assert storage_file.path not in tool.data.python_code.storage_allowed_paths

    @pytest.mark.django_db
    def test_no_surface_storage_items_with_session_yields_session_fallback(
        self, graph, task_node, surface_a, storage_py_tool
    ):
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=storage_py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)
        session = Session.objects.create(
            graph=graph, status=Session.SessionStatus.PENDING, variables={}
        )

        graph_data = SessionManagerService().create_session_data(
            session, start_node=graph.start_node_list.first()
        ).graph

        task_data = graph_data.task_node_list[0]
        tool = task_data.tools[0]
        assert tool.data.python_code.storage_allowed_paths == [f"sessions/{session.pk}/"]

    @pytest.mark.django_db
    def test_no_surface_storage_items_in_a_subflow_yields_empty_list_not_none(
        self, graph, task_node, surface_a, storage_py_tool
    ):
        """A subflow is built without a session, so there is no session folder to fall back to."""
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=storage_py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_as_subflow(graph)

        task_data = graph_data.task_node_list[0]
        tool = task_data.tools[0]
        assert tool.data.python_code.storage_allowed_paths == []

    @pytest.mark.django_db
    def test_use_storage_false_tool_keeps_none(
        self, graph, task_node, surface_a, storage_file, py_tool
    ):
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_view="allow"
        )
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        tool = task_data.tools[0]
        assert tool.data.python_code.storage_allowed_paths is None


class TestStorageToolAllowedPathsScopedToGraphAttachedFiles:
    """A surface may grant a StorageFile the flow never attached. The flow's
    GraphStorageFile rows are a ceiling on top of the surface: effective set =
    surface grants ∩ files attached to the graph."""

    @pytest.mark.django_db
    def test_surface_granted_file_not_attached_to_graph_is_excluded(
        self, graph, task_node, surface_a, storage_file, storage_py_tool
    ):
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_view="allow"
        )
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=storage_py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert task_data.s3_files == []
        tool = task_data.tools[0]
        assert storage_file.path not in (
            tool.data.python_code.storage_allowed_paths or []
        )

    @pytest.mark.django_db
    def test_surface_granted_file_attached_to_graph_is_included(
        self, graph, task_node, surface_a, storage_file, storage_py_tool
    ):
        GraphStorageFile.objects.create(graph=graph, storage_file=storage_file)
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_view="allow"
        )
        SurfacePythonTool.objects.create(
            surface=surface_a, python_tool=storage_py_tool, mode=ToolMode.ALLOW
        )
        task_node.surface_list.set([surface_a])
        wire_entrypoint(graph, task_node)

        graph_data = graph_data_for_run(graph)

        task_data = graph_data.task_node_list[0]
        assert [f.id for f in task_data.s3_files] == [storage_file.pk]
        tool = task_data.tools[0]
        assert tool.data.python_code.storage_allowed_paths == [storage_file.path, session_folder(graph)]

    @pytest.mark.django_db
    def test_graph_id_none_skips_ceiling_surface_stays_authoritative(
        self, task_node, surface_a, storage_file
    ):
        SurfaceStorageItem.objects.create(
            surface=surface_a, storage_file=storage_file, can_view="allow"
        )
        task_node.surface_list.set([surface_a])

        service = TaskNodePayloadService(ConverterService())
        task_data = service.build_task_node_data(
            task_node,
            node_name="task-node-payload",
            graph_id=None,
            session_id=None,
            default_model_resolver=OrgDefaultModelResolver(None, roles=()),
        )

        assert [f.id for f in task_data.s3_files] == [storage_file.pk]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("attached_path", "granted_path", "included"),
    [
        pytest.param("docs/", "docs/a.pdf", True, id="file-nested-in-an-attached-folder"),
        pytest.param("docs/a.pdf", "docs/", False, id="folder-grant-broader-than-the-attached-file"),
        pytest.param("docs/", "docsx/c.pdf", False, id="near-miss-prefix-without-a-slash"),
    ],
)
def test_the_flow_ceiling_matches_on_path_prefix(
    graph, task_node, surface_a, storage_py_tool, org, attached_path, granted_path, included
):
    """A folder attached to the flow covers surface-granted files inside it, never the reverse."""
    attached = StorageFile.objects.create(
        org=org,
        name="attached",
        path=attached_path,
        item_type="folder" if attached_path.endswith("/") else "file",
    )
    granted = StorageFile.objects.create(
        org=org,
        name="granted",
        path=granted_path,
        item_type="folder" if granted_path.endswith("/") else "file",
    )
    GraphStorageFile.objects.create(graph=graph, storage_file=attached)
    SurfaceStorageItem.objects.create(surface=surface_a, storage_file=granted, can_view="allow")
    SurfacePythonTool.objects.create(
        surface=surface_a, python_tool=storage_py_tool, mode=ToolMode.ALLOW
    )
    task_node.surface_list.set([surface_a])
    wire_entrypoint(graph, task_node)

    task_data = graph_data_for_run(graph).task_node_list[0]

    if included:
        assert [f.id for f in task_data.s3_files] == [granted.pk]
        assert task_data.tools[0].data.python_code.storage_allowed_paths == [
            granted_path,
            session_folder(graph),
        ]
    else:
        assert task_data.s3_files == []
        assert granted_path not in (task_data.tools[0].data.python_code.storage_allowed_paths or [])
