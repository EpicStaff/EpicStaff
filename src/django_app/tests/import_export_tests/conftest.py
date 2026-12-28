import uuid
from unittest.mock import patch

import pytest

from tests.fixtures import *  # noqa: F401,F403
from tests.import_export_tests.venv_fakes import (
    LIBRARY_CLIENT,
    SANDBOX_CLIENT,
    FakeLibrarySandbox,
    FakeSandbox,
)

from tables.models import (
    AgentNode,
    Graph,
    StartNode,
    PythonCode,
)
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
)
from agents.models import (
    AgentDefinition,
    Surface,
    SurfacePythonTool,
    ToolMode,
)
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.import_export.registry import entity_registry
from tools.models import PythonCodeTool


@pytest.fixture
def sandbox():
    fake = FakeSandbox()
    with patch(SANDBOX_CLIENT, fake):
        yield fake


@pytest.fixture
def library_sandbox():
    fake = FakeLibrarySandbox()
    with patch(LIBRARY_CLIENT, fake):
        yield fake


@pytest.fixture
def export_service():
    return ExportService(entity_registry)


@pytest.fixture
def import_service(default_org):
    # Default org_id to the test default_org so import tests that don't pass it
    # explicitly land created Graph rows in a real org (NOT NULL).
    service = ImportService(entity_registry)
    _original = service.import_data

    def _import_data(
        export_data,
        main_entity,
        settings=None,
        org_id=None,
        effective_permissions=None,
    ):
        return _original(
            export_data,
            main_entity,
            settings=settings,
            org_id=org_id if org_id is not None else default_org.id,
            effective_permissions=effective_permissions,
        )

    service.import_data = _import_data
    return service


@pytest.fixture
def cdt_condition_group_factory():
    """Factory building a Graph -> CDT node -> [Section] -> ConditionGroup
    chain, for tests of CDT condition-group export/serialization."""

    def _create(org, *, graph_name="cdt-test", with_section=True, **group_kwargs):
        graph = Graph.objects.create(name=graph_name, org=org)
        cdt_node = ClassificationDecisionTableNode.objects.create(
            graph=graph, node_name="cdt_node"
        )
        section = None
        if with_section:
            section = ClassificationConditionGroupSection.objects.create(
                id=uuid.uuid4(),
                classification_decision_table_node=cdt_node,
                name="Test Section",
                metadata={"color": "red"},
            )
        group = ClassificationConditionGroup.objects.create(
            classification_decision_table_node=cdt_node,
            group_name="group1",
            order=0,
            section=section,
            **group_kwargs,
        )
        return graph, cdt_node, section, group

    return _create


@pytest.fixture
def rich_seeded_db(
    llm_config,
    embedding_config,
    default_org,
):
    """
    Tools, LLM/embedding configs and a graph structure — everything
    needed for import/export testing.
    """
    # --- Tools ---
    code = PythonCode.objects.create(
        code="def main(arg1, arg2): return None",
        entrypoint="main",
    )
    custom_tool = PythonCodeTool.objects.create(
        name="custom_tool1",
        description="description",
        python_code=code,
        org=default_org,
    )

    # --- Graph ---
    graph = Graph.objects.create(
        name="graph1",
        metadata={"nodes": [], "edges": []},
        org=default_org,
    )

    start_node = StartNode.objects.create(graph=graph, variables={})

    return {
        "graph": graph,
        "llm_config": llm_config,
        "embedding_config": embedding_config,
        "python_code_tool": custom_tool,
        "python_code": code,
        "start_node": start_node,
    }


@pytest.fixture
def exportable_agent_definition(rich_seeded_db, default_org):
    """Import/export vehicle for the mechanism-level tests (org scoping, API-key
    stamping, import permissions): an AgentDefinition that pulls in an LLMConfig
    dependency and an owned Surface carrying an org-owned python tool."""
    definition = AgentDefinition.objects.create(
        org=default_org,
        name="agent_def_1",
        description="description",
        instruction_list=[{"name": "Instruction_1.md", "content": "instructions"}],
        llm_config=rich_seeded_db["llm_config"],
    )

    surface = Surface.objects.create(
        org=default_org,
        name="owned_surface_1",
        instructions="owned surface instructions",
        owner_agent=definition,
    )
    SurfacePythonTool.objects.create(
        surface=surface,
        python_tool=rich_seeded_db["python_code_tool"],
        mode=ToolMode.ALLOW,
    )

    return definition


@pytest.fixture
def exportable_graph_with_agent_node(exportable_agent_definition, default_org):
    """Import/export vehicle for the flow-level mechanism tests: a graph whose
    AgentNode drags in an AgentDefinition, its LLMConfig and its Surface tools."""
    graph = Graph.objects.create(
        name="agent flow",
        metadata={"nodes": [], "edges": []},
        org=default_org,
    )
    StartNode.objects.create(graph=graph, variables={})
    AgentNode.objects.create(
        graph=graph,
        node_name="agent_node_1",
        agent_definition=exportable_agent_definition,
    )

    return graph
