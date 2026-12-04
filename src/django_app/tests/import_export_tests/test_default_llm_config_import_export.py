"""An agent's or a Classification Decision Table's use of the organization default model
through export and import.

The default itself is not exported: the imported entity uses the default of the
organization it is imported into, resolved when a run starts.
"""

import io
import json

import pytest

from agents.models import AgentDefinition
from ai_models.models import LLMConfig
from tables.import_export.enums import EntityType
from tables.import_export.schemas import ImportSettings
from tables.models import Graph
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.import_export_service import ViewSetImportExportService
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import beta, superadmin  # noqa: F401


@pytest.fixture
def agent_on_the_default(exportable_agent_definition, default_org):
    exportable_agent_definition.fallback_llm_config = LLMConfig.objects.create(
        custom_name="fallback config",
        model=exportable_agent_definition.llm_config.model,
        org=default_org,
    )
    exportable_agent_definition.llm_config = None
    exportable_agent_definition.use_default_llm_config = True
    exportable_agent_definition.save()
    return exportable_agent_definition


@pytest.mark.django_db
def test_an_agent_on_the_default_imports_on_the_default_and_keeps_its_fallback(
    agent_on_the_default, export_service, beta, superadmin
):
    data = export_service.export_entities(
        EntityType.AGENT_DEFINITION, [agent_on_the_default.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data

    ViewSetImportExportService(EntityType.AGENT_DEFINITION).import_entity(
        io.BytesIO(json.dumps(data).encode()),
        superadmin,
        settings=ImportSettings(),
        org_id=beta.id,
    )

    imported = AgentDefinition.objects.select_related("fallback_llm_config").get(org=beta)
    assert (
        imported.use_default_llm_config,
        imported.llm_config_id,
        imported.fallback_llm_config.org_id,
        imported.fallback_llm_config.custom_name,
    ) == (True, None, beta.id, "fallback config")


@pytest.mark.django_db
def test_a_classification_table_on_the_default_imports_on_the_default(
    default_org, export_service, import_service
):
    graph = Graph.objects.create(name="table-on-default", org=default_org)
    ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="router", use_default_llm_config=True
    )
    data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data

    id_mapper, _ = import_service.import_data(data, EntityType.GRAPH, org_id=default_org.id)

    imported = ClassificationDecisionTableNode.objects.get(
        graph_id=id_mapper.get_created_ids(EntityType.GRAPH)[0]
    )
    assert (imported.use_default_llm_config, imported.default_llm_config_id) == (True, None)
