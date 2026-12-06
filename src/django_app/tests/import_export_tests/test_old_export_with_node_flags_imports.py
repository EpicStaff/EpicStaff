"""An export file from a release that still had the node storage flags imports unchanged.

The flags reached nothing in the importing organization, so the import ignores them; the
file format version stays what it was (no converter step, no new version).
"""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import Graph, PythonCode
from tables.models.graph_models import ClassificationDecisionTableNode, PythonNode, WebhookTriggerNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

# The flags each node type carried in older export files.
OLD_FLAGS = {
    "PythonNode": {"storage_grant_read": True, "storage_grant_write": True, "storage_grant_delete": False},
    "WebhookTriggerNode": {"storage_grant_read": False, "storage_grant_write": True, "storage_grant_delete": True},
    "ClassificationDecisionTableNode": {
        f"{slot}_storage_grant_{grant}": True for slot in ("pre", "post") for grant in ("read", "write", "delete")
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
def test_old_export_file_with_storage_grant_flags_still_imports_and_the_flags_are_ignored(
    client_as, admin_acme, acme
):
    graph = Graph.objects.create(name="old-release-flow", org=acme)
    PythonNode.objects.create(graph=graph, node_name="parse", python_code=_code())
    WebhookTriggerNode.objects.create(graph=graph, node_name="hook", python_code=_code())
    ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="classify", pre_python_code=_code(), post_python_code=_code()
    )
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
    assert sorted(PythonNode.objects.filter(graph=imported).values_list("node_name", "storage_access_list")) == [
        ("parse", None)
    ]
    assert WebhookTriggerNode.objects.get(graph=imported).storage_access_list is None
    classify = ClassificationDecisionTableNode.objects.get(graph=imported)
    assert (classify.pre_storage_access_list, classify.post_storage_access_list) == (None, None)
