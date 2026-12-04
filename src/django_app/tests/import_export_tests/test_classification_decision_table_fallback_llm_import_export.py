"""The classification decision table's fallback LLM config through flow export/import.

It travels by reference like the node's default LLM config: the config itself is exported
as a dependency and the node is re-pointed at the config the import mapped it to.
"""

import pytest
from ai_models.models import LLMConfig, LLMModel, Provider
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.strategies.nodes.classification_decision_table_node import (
    ClassificationDecisionTableNodeStrategy,
)
from tables.models import Graph
from tables.models.graph_models import ClassificationDecisionTableNode

from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

FALLBACK_NAME = "Backup"


def make_fallback_config(org) -> LLMConfig:
    return LLMConfig.objects.create(
        custom_name=FALLBACK_NAME,
        model=LLMModel.objects.create(
            name="fallback-model", llm_provider=Provider.objects.get_or_create(name="openai")[0]
        ),
        org=org,
    )


@pytest.fixture
def source_flow(default_org, llm_config):
    graph = Graph.objects.create(name="fallback-flow", org=default_org)
    fallback = make_fallback_config(default_org)
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="cdt", default_llm_config=llm_config, fallback_llm_config=fallback
    )
    return graph, node, fallback


def imported_node(id_mapper) -> ClassificationDecisionTableNode:
    new_graph_id = id_mapper.get_created_ids(EntityType.GRAPH)[0]
    return ClassificationDecisionTableNode.objects.select_related("fallback_llm_config").get(
        graph_id=new_graph_id
    )


@pytest.mark.django_db
def test_flow_export_carries_the_fallback_config(source_flow, export_service):
    graph, node, fallback = source_flow

    data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data

    assert FALLBACK_NAME in [config["custom_name"] for config in data[EntityType.LLM_CONFIG]]
    [exported_node] = data[EntityType.GRAPH][0]["nodes"]
    assert exported_node["fallback_llm_config"] == fallback.id


@pytest.mark.django_db
def test_flow_import_into_the_same_org_points_at_the_mapped_config(
    source_flow, export_service, import_service, default_org
):
    graph, _, fallback = source_flow
    data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data

    id_mapper, _ = import_service.import_data(data, EntityType.GRAPH, org_id=default_org.id)

    node = imported_node(id_mapper)
    assert node.fallback_llm_config_id == id_mapper.get_or_none(EntityType.LLM_CONFIG, fallback.id)
    assert node.fallback_llm_config.org_id == default_org.id
    assert node.fallback_llm_config.custom_name == FALLBACK_NAME
    assert node.fallback_llm_config_id != node.default_llm_config_id


@pytest.mark.django_db
def test_import_never_binds_a_raw_fallback_id_from_the_file(default_org, beta):
    graph = Graph.objects.create(name="target", org=default_org)
    foreign = make_fallback_config(beta)
    id_mapper = IDMapper()
    id_mapper.map(EntityType.GRAPH, 1, graph.id)

    node = ClassificationDecisionTableNodeStrategy().create_entity(
        {"graph": 1, "node_name": "cdt", "fallback_llm_config": foreign.id},
        id_mapper,
        org_id=default_org.id,
    )

    assert node.fallback_llm_config_id is None

