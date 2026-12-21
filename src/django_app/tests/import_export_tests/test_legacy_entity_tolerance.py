"""Old export files still contain CrewAI-era entity types ("Project", "Agent",
"CrewTag") and CrewNode entries in `nodes`. Those strategies are gone, but the
EntityType/NodeType enum members are deliberately kept so the files still parse.
Old flows can also carry a `conditional_edge_list`, a feature since removed.
Importing such a file must succeed with the unsupported parts skipped — never a
KeyError / 500.
"""

from copy import deepcopy

import pytest

from tables.models import Graph, GraphTag, PythonCode, PythonNode
from ai_models.models import LLMConfig
from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType, NodeType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from tables.import_export.services.import_service import ImportService
from tables.import_export.schemas import ImportSettings
from tables.import_export.preparation import leave_out_skipped_entities
from django.urls import reverse
from rest_framework import status
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import acme, admin_acme, client_as, role_org_admin  # noqa: F401


LEGACY_ENTITY_TYPES = (
    EntityType.CREW,
    EntityType.AGENT,
    EntityType.CREW_TAG,
    EntityType.AGENT_TAG,
    EntityType.CREW_NODE,
)


def _python_node_entry(node_id: int, name: str) -> dict:
    return {
        "id": node_id,
        "node_type": NodeType.PYTHON_NODE,
        "node_name": name,
        "python_code": {
            "code": "def main(**kwargs):\n    return 1\n",
            "entrypoint": "main",
            "libraries": "",
            "global_kwargs": {},
        },
        "input_map": {},
        "metadata": {},
    }


@pytest.fixture
def legacy_export_data():
    """A flow export from before the CrewAI removal: crews, agents and tags that used
    to back a CrewNode, a flow whose nodes are that CrewNode plus two PythonNodes, an
    edge between the PythonNodes, an edge into the CrewNode, and one entity that is
    still supported (a flow tag)."""
    return {
        "main_entity": EntityType.GRAPH,
        EntityType.CREW_TAG: [{"id": 1, "name": "legacy crew tag"}],
        EntityType.AGENT_TAG: [{"id": 7, "name": "legacy agent tag"}],
        EntityType.AGENT: [{"id": 2, "role": "r", "goal": "g", "backstory": "b"}],
        EntityType.CREW: [{"id": 3, "name": "legacy crew", "agents": [2]}],
        EntityType.GRAPH_TAG: [{"id": 6, "name": "kept flow tag", "predefined": False}],
        EntityType.GRAPH: [
            {
                "id": 4,
                "name": "legacy flow",
                "description": "",
                "metadata": {"nodes": [], "edges": []},
                "nodes": [
                    _python_node_entry(8, "first"),
                    _python_node_entry(9, "second"),
                    {
                        "id": 5,
                        "node_type": NodeType.CREW_NODE,
                        "node_name": "legacy crew node",
                        "crew": 3,
                        "metadata": {},
                    },
                ],
                "edge_list": [
                    {"start_node_id": 8, "end_node_id": 9},
                    {"start_node_id": 8, "end_node_id": 5},
                ],
                "conditional_edge_list": [],
            }
        ],
    }


@pytest.mark.django_db
def test_legacy_entities_are_skipped_and_the_rest_of_the_file_is_imported(
    legacy_export_data, default_org
):
    id_mapper, _ = ImportService(entity_registry).import_data(
        legacy_export_data,
        EntityType.GRAPH,
        settings=ImportSettings(),
        org_id=default_org.id,
    )

    new_graph = Graph.objects.get(id=id_mapper.get_created_ids(EntityType.GRAPH)[0])
    assert new_graph.name == "legacy flow"
    assert new_graph.org_id == default_org.id
    nodes_by_name = {node.node_name: node for node in new_graph.python_node_list.all()}
    assert set(nodes_by_name) == {"first", "second"}
    assert [(edge.start_node_id, edge.end_node_id) for edge in new_graph.edge_list.all()] == [
        (nodes_by_name["first"].id, nodes_by_name["second"].id)
    ]
    assert GraphTag.objects.filter(name="kept flow tag").exists()
    for entity_type in LEGACY_ENTITY_TYPES:
        assert id_mapper.get_created_ids(entity_type) == []
    assert id_mapper.skipped == EXPECTED_UNSUPPORTED


# What an import reports for `legacy_export_data`, in file order: the top-level entries by
# the order of the file's keys, then the flow's CrewNode.
EXPECTED_UNSUPPORTED = [
    {"entity_type": "CrewTag", "entity_id": 1, "name": "legacy crew tag", "reason": "unsupported"},
    {"entity_type": "AgentTag", "entity_id": 7, "name": "legacy agent tag", "reason": "unsupported"},
    {"entity_type": "Agent", "entity_id": 2, "name": "r", "reason": "unsupported"},
    {"entity_type": "Project", "entity_id": 3, "name": "legacy crew", "reason": "unsupported"},
    {"entity_type": "CrewNode", "entity_id": 5, "name": "legacy crew node", "reason": "unsupported"},
]


@pytest.fixture
def acme_client(client_as, admin_acme, acme):  # noqa: F811
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.mark.django_db
def test_a_synchronous_flow_import_reports_the_unsupported_entries_it_left_out(
    legacy_export_data, acme_client, acme
):
    legacy_export_data["version"] = IMPORT_VERSION

    response = acme_client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=legacy_export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["skipped"] == EXPECTED_UNSUPPORTED
    assert Graph.objects.get(org=acme, name="legacy flow").python_node_list.count() == 2


@pytest.mark.django_db
def test_a_synchronous_import_of_a_file_with_nothing_unsupported_reports_no_skipped_entries(
    legacy_export_data, acme_client
):
    current_file = {
        "main_entity": EntityType.GRAPH,
        "version": IMPORT_VERSION,
        EntityType.GRAPH: legacy_export_data[EntityType.GRAPH],
    }
    flow = current_file[EntityType.GRAPH][0]
    flow["nodes"] = flow["nodes"][:2]
    flow["edge_list"] = flow["edge_list"][:1]

    response = acme_client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=current_file, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["skipped"] == []


@pytest.mark.django_db
def test_a_partial_import_reports_the_crew_nodes_it_left_out_and_returns_the_other_nodes(
    acme_client, acme
):
    source = Graph.objects.create(name="Source", org=acme)
    python_node = PythonNode.objects.create(
        graph=source,
        node_name="kept python",
        python_code=PythonCode.objects.create(
            code="def main(**kwargs):\n    return 1\n", entrypoint="main"
        ),
    )
    export_data = (
        GraphPartialExportService(entity_registry)
        .export(
            [NodeRef(entity_type=EntityType.PYTHON_NODE, node_id=python_node.id)],
            org_id=acme.id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    export_data[EntityType.CREW_NODE] = [{"id": 5, "node_name": "legacy crew node", "crew": 3}]
    target = Graph.objects.create(name="Target", org=acme)

    response = acme_client.post(
        reverse("graphs-partial-import", args=[target.id]),
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["skipped"] == [
        {"entity_type": "CrewNode", "entity_id": 5, "name": "legacy crew node", "reason": "unsupported"}
    ]
    assert [node["node_name"] for node in body["content"]["python_node_list"]] == ["kept python"]


@pytest.mark.django_db
def test_the_import_review_lists_none_of_the_unsupported_entries(
    legacy_export_data, acme_client
):
    legacy_export_data["version"] = IMPORT_VERSION
    flow = legacy_export_data[EntityType.GRAPH][0]
    flow["nodes"][2]["python_code"] = flow["nodes"][0]["python_code"]

    response = acme_client.post(
        reverse("graphs-inspect-import"),
        {"file": data_to_json_file(data=legacy_export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    # The CrewNode carries code, so the review would list it were it not left out.
    listed = [(item["node_id"], item["node_name"]) for item in response.json()["review_items"]]
    assert listed == [(8, "first"), (9, "second")]


def test_leaving_out_unsupported_entries_keeps_the_input_and_the_flow_s_other_nodes():
    data = {
        EntityType.AGENT: [{"id": 2, "role": "analyst"}, {"id": 3, "name": 42}, {"id": 4}],
        EntityType.GRAPH: [
            {
                "id": 4,
                "nodes": [
                    {"id": 5, "node_type": NodeType.CREW_NODE, "node_name": "crew step"},
                    {"id": 6, "node_type": ["not text"]},
                    {"id": 8, "node_type": NodeType.PYTHON_NODE, "node_name": "kept"},
                ],
            },
            {"id": 9, "nodes": [{"id": 10, "node_type": NodeType.PYTHON_NODE}]},
        ],
    }
    original = deepcopy(data)

    kept, skipped = leave_out_skipped_entities(data, entity_registry)

    assert data == original
    assert [(entry["entity_id"], entry["name"]) for entry in skipped] == [
        (2, "analyst"),
        (3, "42"),
        (4, None),
        (5, "crew step"),
    ]
    assert EntityType.AGENT not in kept
    assert [node["id"] for node in kept[EntityType.GRAPH][0]["nodes"]] == [6, 8]
    assert kept[EntityType.GRAPH][1] is data[EntityType.GRAPH][1]


LEGACY_CONDITIONAL_EDGE_CODE = "def main(**kwargs):\n    return 'legacy branch'\n"


@pytest.fixture
def legacy_conditional_edge_export_data():
    """A flow exported while conditional edges existed: one PythonNode and a
    conditional edge branching off it, carrying its own PythonCode."""
    return {
        "main_entity": EntityType.GRAPH,
        "version": IMPORT_VERSION,
        EntityType.GRAPH: [
            {
                "id": 40,
                "name": "legacy branching flow",
                "description": "",
                "metadata": {"nodes": [], "edges": []},
                "nodes": [
                    {
                        "id": 41,
                        "node_type": NodeType.PYTHON_NODE,
                        "node_name": "router",
                        "python_code": {
                            "code": "def main(**kwargs):\n    return 1\n",
                            "entrypoint": "main",
                            "libraries": "",
                            "global_kwargs": {},
                        },
                        "input_map": {},
                        "metadata": {},
                    }
                ],
                "edge_list": [],
                "conditional_edge_list": [
                    {
                        "id": 42,
                        "graph": 40,
                        "source_node_id": 41,
                        "python_code": {
                            "code": LEGACY_CONDITIONAL_EDGE_CODE,
                            "entrypoint": "main",
                            "libraries": "",
                            "global_kwargs": {},
                        },
                        "input_map": {},
                        "metadata": {},
                    }
                ],
            }
        ],
    }


@pytest.mark.django_db
def test_legacy_conditional_edges_are_dropped_not_imported(
    legacy_conditional_edge_export_data, default_org
):
    python_code_count_before = PythonCode.objects.count()

    id_mapper, _ = ImportService(entity_registry).import_data(
        legacy_conditional_edge_export_data,
        EntityType.GRAPH,
        settings=ImportSettings(),
        org_id=default_org.id,
    )

    new_graph = Graph.objects.get(id=id_mapper.get_created_ids(EntityType.GRAPH)[0])
    assert new_graph.name == "legacy branching flow"
    assert PythonNode.objects.filter(graph=new_graph).count() == 1
    # Only the PythonNode's code is created; the edge's code is discarded with it.
    assert PythonCode.objects.count() == python_code_count_before + 1
    assert not PythonCode.objects.filter(code=LEGACY_CONDITIONAL_EDGE_CODE).exists()


@pytest.fixture
def llm_config_strategy():
    yield entity_registry.get_strategy(EntityType.LLM_CONFIG)


def _llm_model_mapper(llm_model) -> IDMapper:
    id_mapper = IDMapper()
    id_mapper.map(EntityType.LLM_MODEL, llm_model.id, llm_model.id, was_created=False)
    return id_mapper


def _exported_llm_config_entry(strategy, config, **changes) -> dict:
    entry = deepcopy(strategy.export_entity(config))
    entry["id"] = config.id + 100_000
    entry.update(changes)
    return entry


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_parameters", "entry_changes", "drop_parameters", "reused", "imported_parameters"),
    [
        (None, {}, True, False, {}),
        ({}, {}, True, True, {}),
        (None, {"field_from_a_newer_version": "value"}, False, True, None),
        (
            None,
            {"parameters": {"temperature": 1.1}, "field_from_a_newer_version": "value"},
            False,
            False,
            {"temperature": 1.1},
        ),
    ],
    ids=[
        "no-parameters-vs-config-with-some-creates",
        "no-parameters-vs-config-without-reuses",
        "unknown-field-on-a-match-reuses",
        "unknown-field-on-a-new-config-creates",
    ],
)
def test_llm_config_entry_from_another_version_is_reused_or_created(
    llm_config_strategy,
    llm_config,
    default_org,
    stored_parameters,
    entry_changes,
    drop_parameters,
    reused,
    imported_parameters,
):
    if stored_parameters is not None:
        LLMConfig.objects.filter(pk=llm_config.pk).update(parameters=stored_parameters)
        llm_config.refresh_from_db()
    entry = _exported_llm_config_entry(llm_config_strategy, llm_config, **entry_changes)
    if drop_parameters:
        del entry["parameters"]

    imported = llm_config_strategy.import_entity(
        entry, _llm_model_mapper(llm_config.model), is_main=False, org_id=default_org.id
    )

    assert (imported.pk == llm_config.pk) is reused
    if imported_parameters is not None:
        imported.refresh_from_db()
        assert imported.parameters == imported_parameters
