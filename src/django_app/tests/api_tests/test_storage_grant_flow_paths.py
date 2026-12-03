"""The retired storage grant flags across export/import, partial import and version snapshots.

The flags no longer give code any access (file access lists do), so every path carries
them as they are, until their columns go. File access lists in versions are pinned by
`test_storage_access_list_restore`, in copies by `test_machine_file_access_ceiling`.
Exercised over HTTP with the real services.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, PythonCode
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Edge,
    PythonNode,
    StartNode,
    WebhookTriggerNode,
)
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

# Every action on a type.
ALL_PERMISSIONS = (
    Permission.CREATE
    | Permission.READ
    | Permission.UPDATE
    | Permission.DELETE
    | Permission.EXPORT
    | Permission.USE
)


def _flags(prefix, values):
    names = [f"{prefix}storage_grant_{action}" for action in ("read", "write", "delete")]
    return dict(zip(names, values, strict=True))


def _code():
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main")


MODELS = (
    PythonNode,
    WebhookTriggerNode,
    ClassificationDecisionTableNode,
)


LIST_KEYS = {
    "PythonNode": "python_node_list",
    "WebhookTriggerNode": "webhook_trigger_node_list",
    "ClassificationDecisionTableNode": "classification_decision_table_node_list",
}


def _flag_state(graph) -> dict:
    """Every grant flag of the flow, per model, in a form that does not depend on node ids.

    `graph` is a Graph, or the `content` of a partial import (nothing of which is stored).
    """
    state = {}
    for model in MODELS:
        columns = sorted(field.name for field in model._meta.fields if "storage_grant_" in field.name)
        if isinstance(graph, dict):
            rows = [[node[name] for name in columns] for node in graph[LIST_KEYS[model.__name__]]]
        else:
            rows = model.objects.filter(graph=graph).values_list(*columns)
        state[model.__name__] = sorted(
            (tuple(zip(columns, row, strict=True)) for row in rows), key=repr
        )
    return state


@pytest.fixture
def source(acme):
    graph = Graph.objects.create(name="granted-flow", org=acme)
    start = StartNode.objects.create(graph=graph, variables={})
    nodes = [
        PythonNode.objects.create(graph=graph, python_code=_code(), **_flags("", (True, False, False))),
        PythonNode.objects.create(graph=graph, python_code=_code()),
        WebhookTriggerNode.objects.create(
            graph=graph, node_name="hook", python_code=_code(), **_flags("", (False, True, False))
        ),
        ClassificationDecisionTableNode.objects.create(
            graph=graph,
            pre_python_code=_code(),
            post_python_code=_code(),
            **_flags("pre_", (True, True, True)),
            **_flags("post_", (False, False, False)),
        ),
    ]
    Edge.objects.create(graph=graph, start_node_id=start.pk, end_node_id=nodes[0].pk)
    return graph


@pytest.fixture
def target(acme):
    graph = Graph.objects.create(name="target-flow", org=acme)
    StartNode.objects.create(graph=graph, variables={})
    return graph


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _export(graph):
    return (
        ExportService(entity_registry)
        .export_entities(
            EntityType.GRAPH, [graph.id], org_id=graph.org_id, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )


def _import(client, graph):
    response = client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=_export(graph), filename="flow.json")},
        format="multipart",
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    return Graph.objects.get(pk=response.data["id"]) if "id" in response.data else Graph.objects.latest("pk")


def _partial_import(client, source, target):
    refs = [
        NodeRef(entity_type=entity_type, node_id=node.pk)
        for entity_type, node in (
            (EntityType.PYTHON_NODE, source.python_node_list.all()),
            (EntityType.WEBHOOK_TRIGGER_NODE, source.webhook_trigger_node_list.all()),
            (EntityType.FILE_EXTRACTOR_NODE, source.file_extractor_node_list.all()),
            (EntityType.AUDIO_TRANSCRIPTION_NODE, source.audio_transcription_node_list.all()),
            (
                EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
                source.classification_decision_table_node_list.all(),
            ),
        )
        for node in node
    ]
    result = GraphPartialExportService(entity_registry).export(
        refs, org_id=source.org_id, policy=UNRESTRICTED_EXPORT_POLICY
    )
    assert not result.has_errors, result.errors
    response = client.post(
        reverse("graphs-partial-import", args=[target.id]),
        {"file": data_to_json_file(data=result.data, filename="nodes.json")},
        format="multipart",
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    return response.data["content"]


def _create_from_version(client, source):
    version = GraphVersioningService().save_version(graph=source, name="v1")
    response = client.post(reverse("graph-versions-create-graph", args=[version.id]), format="json")
    assert response.status_code == status.HTTP_201_CREATED, response.content
    return Graph.objects.get(pk=response.data["graph_id"])


def _restore(client, version, graph):
    graph.refresh_from_db()
    return client.post(
        reverse("graph-versions-restore", args=[version.id]),
        {"save_version": graph.save_version},
        format="json",
    )


PATHS = {
    "export_import": lambda client, source, target: _import(client, source),
    "partial_import": lambda client, source, target: _partial_import(client, source, target),
    "create_from_version": lambda client, source, target: _create_from_version(client, source),
}


@pytest.mark.django_db
@pytest.mark.parametrize("path", list(PATHS))
def test_every_flag_survives_every_path_when_the_user_may_hand_it_out(
    path, source, target, admin_client
):
    original = _flag_state(source)

    result = PATHS[path](admin_client, source, target)

    assert _flag_state(result) == original
    flags = {value for rows in original.values() for row in rows for _, value in row}
    assert flags == {True, False}, "the flow must hold ticked and unticked boxes"


@pytest.mark.django_db
def test_the_grants_are_loaded_with_the_flow(source, admin_client):
    response = admin_client.get(reverse("graphs-detail", args=[source.id]))

    assert response.status_code == status.HTTP_200_OK
    assert sorted(
        (node["storage_grant_read"], node["storage_grant_write"], node["storage_grant_delete"])
        for node in response.data["python_node_list"]
    ) == [(False, False, False), (True, False, False)]
    cdt = response.data["classification_decision_table_node_list"][0]
    assert (cdt["pre_storage_grant_read"], cdt["post_storage_grant_read"]) == (True, False)


@pytest.mark.django_db
def test_another_orgs_version_is_a_404(
    source, beta, client_as, custom_role_user
):
    version = GraphVersioningService().save_version(graph=source, name="v1")
    outsider = client_as(
        custom_role_user(beta, "outsider-flow@example.com", {ResourceType.FLOWS: ALL_PERMISSIONS})
    )
    outsider.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    response = _restore(outsider, version, source)

    assert response.status_code == status.HTTP_404_NOT_FOUND
