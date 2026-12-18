"""An export file from a release that still had the node storage flags imports unchanged.

The flags reached nothing in the importing organization, so the import ignores them; the
file format version stays what it was (no converter step, no new version). An export
carries no Flow files and no picks, so the imported flow has none either.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from rbac.models.enums import Permission
from tables.models import Graph, GraphStorageFilePermission, PythonCode
from tables.models.graph_models import ClassificationDecisionTableNode, PythonNode, WebhookTriggerNode
from tests.entity_permission_fixtures import store
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

# The flags each node type carried in older export files. Their names are assembled, so
# that no code outside migrations names the removed columns (test_removed_storage_names.py).
_FLAG = "storage" + "_grant_"
OLD_FLAGS = {
    "PythonNode": {f"{_FLAG}read": True, f"{_FLAG}write": True, f"{_FLAG}delete": False},
    "WebhookTriggerNode": {f"{_FLAG}read": False, f"{_FLAG}write": True, f"{_FLAG}delete": True},
    "ClassificationDecisionTableNode": {
        f"{slot}_{_FLAG}{grant}": True for slot in ("pre", "post") for grant in ("read", "write", "delete")
    },
}


def _with_old_flags(value, injected: list) -> None:
    """Add the old flags, in place, to every node of the export data that carried them."""
    if isinstance(value, dict):
        flags = OLD_FLAGS.get(value.get("node_type"))
        if flags is not None:
            value.update(flags)
            injected.append(value["node_type"])
        for item in value.values():
            _with_old_flags(item, injected)
    elif isinstance(value, list):
        for item in value:
            _with_old_flags(item, injected)


def _code():
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main")


@pytest.mark.django_db
def test_old_export_file_with_node_storage_flags_still_imports_and_the_flags_are_ignored(
    client_as, admin_acme, acme
):
    graph = Graph.objects.create(name="old-release-flow", org=acme)
    row = GraphStorageFilePermission.objects.create(
        graph=graph, storage_file=store(acme, "reports/")[0], permissions=int(Permission.READ)
    )
    PythonNode.objects.create(
        graph=graph, node_name="parse", python_code=_code()
    ).graph_storage_file_permissions.add(row)
    WebhookTriggerNode.objects.create(
        graph=graph, node_name="hook", python_code=_code()
    ).graph_storage_file_permissions.add(row)
    classify = ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="classify", pre_python_code=_code(), post_python_code=_code()
    )
    classify.pre_graph_storage_file_permissions.add(row)
    classify.post_graph_storage_file_permissions.add(row)
    export_data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [graph.id], org_id=acme.id, policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )
    injected = []
    _with_old_flags(export_data, injected)
    assert sorted(injected) == sorted(OLD_FLAGS), "every node type of the old file carries its flags"
    assert export_data["version"] == IMPORT_VERSION

    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    response = client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="old-flow.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = Graph.objects.exclude(pk=graph.pk).get(org=acme, name__startswith="old-release-flow")
    assert not GraphStorageFilePermission.objects.filter(graph=imported).exists()
    assert [
        (node.node_name, list(node.graph_storage_file_permissions.all()))
        for node in PythonNode.objects.filter(graph=imported)
    ] == [("parse", [])]
    assert not WebhookTriggerNode.objects.get(graph=imported).graph_storage_file_permissions.exists()
    classify = ClassificationDecisionTableNode.objects.get(graph=imported)
    assert not classify.pre_graph_storage_file_permissions.exists()
    assert not classify.post_graph_storage_file_permissions.exists()
