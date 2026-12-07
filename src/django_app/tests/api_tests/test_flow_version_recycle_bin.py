"""Flow versions in the recycle bin: deleted alone or with their flow, listed in their own tab,
named in their flow's contents, and restored into their flow's history.

The lifecycle, cross-org, paging and "Deleted by" checks every bin gets run on the
`flow_version` case in recycle_bin_cases.CASES.
"""

import pytest

from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion, PythonCode, WebhookTrigger
from tables.models.graph_models import PythonNode, WebhookTriggerNode
from tables.services.secrets import secret_service
from tables.services.secrets.secret_code_inspector import SecretCodeInspector
from tables.services.trigger_nodes import TriggerNodeInspector
from tests.api_tests.recycle_bin_cases import FLOW_VERSIONS_BIN_URL, FLOW_VERSIONS_URL, FLOWS_URL
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.user_summary_helpers import expected_user_summary

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("retention_seven_days")]


def _results(response) -> list[dict]:
    assert response.status_code == 200, response.content
    body = response.json()
    return body["results"] if isinstance(body, dict) else body


def _bin(client, list_url) -> list[dict]:
    return _results(client.get(f"{list_url}recycle-bin/"))


def _detail(entry: dict, label: str):
    return next(detail["value"] for detail in entry["details"] if detail["label"] == label)


def _history(client, flow: Graph) -> set[int]:
    return {version["id"] for version in _results(client.get(f"{FLOW_VERSIONS_URL}?graph_id={flow.pk}"))}


def _save_version(flow: Graph, name: str, description: str = "") -> GraphVersion:
    return GraphVersioningService().save_version(flow, name=name, description=description)


def test_deleted_version_is_listed_with_its_flow(acme_admin_client, admin_acme, acme):
    flow = Graph.objects.create(org=acme, name="Orders")
    version = _save_version(flow, "Before launch", description="The reviewed flow")

    assert acme_admin_client.delete(f"{FLOW_VERSIONS_URL}{version.pk}/").status_code == 204

    entries = _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL)
    assert [(entry["id"], entry["name"]) for entry in entries] == [(version.pk, "Before launch")]
    assert _detail(entries[0], "Flow") == "Orders"
    assert _detail(entries[0], "Description") == "The reviewed flow"
    assert _detail(entries[0], "Deleted by") == expected_user_summary(admin_acme)
    assert entries[0]["contents"] == []


def test_version_deleted_with_its_flow_is_listed_and_in_the_flow_contents(
    acme_admin_client, admin_acme, acme
):
    flow = Graph.objects.create(org=acme, name="Orders")
    version = _save_version(flow, "Before launch")

    assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204

    version_entries = _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL)
    assert [entry["id"] for entry in version_entries] == [version.pk]
    # Deleted with its flow: the flow's deleter is the version's.
    assert _detail(version_entries[0], "Deleted by") == expected_user_summary(admin_acme)
    flow_entry = _bin(acme_admin_client, FLOWS_URL)[0]
    assert {"name": "Before launch", "kind": "flow_version"} in flow_entry["contents"]


def test_restore_with_live_flow_returns_it_to_history(acme_admin_client, acme):
    flow = Graph.objects.create(org=acme, name="Orders")
    kept = _save_version(flow, "Kept")
    deleted = _save_version(flow, "Deleted")
    acme_admin_client.delete(f"{FLOW_VERSIONS_URL}{deleted.pk}/")
    assert _history(acme_admin_client, flow) == {kept.pk}

    response = acme_admin_client.post(f"{FLOW_VERSIONS_BIN_URL}{deleted.pk}/restore/")

    assert response.status_code == 200, response.content
    assert response.json()["id"] == deleted.pk
    assert _history(acme_admin_client, flow) == {kept.pk, deleted.pk}
    assert _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL) == []


def test_flow_restore_brings_back_versions_of_its_batch_only(acme_admin_client, acme):
    flow = Graph.objects.create(org=acme, name="Orders")
    deleted_alone = _save_version(flow, "Deleted alone")
    deleted_with_flow = _save_version(flow, "Deleted with the flow")
    acme_admin_client.delete(f"{FLOW_VERSIONS_URL}{deleted_alone.pk}/")
    acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/")

    assert acme_admin_client.post(f"{FLOWS_URL}{flow.pk}/restore/").status_code == 200

    assert _history(acme_admin_client, flow) == {deleted_with_flow.pk}
    assert [entry["id"] for entry in _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL)] == [deleted_alone.pk]

    assert acme_admin_client.post(f"{FLOW_VERSIONS_BIN_URL}{deleted_alone.pk}/restore/").status_code == 200
    assert _history(acme_admin_client, flow) == {deleted_alone.pk, deleted_with_flow.pk}


def test_restoring_a_version_brings_back_none_of_its_batch_trigger_nodes_or_secret_code(acme):
    # Binned with its flow, a version shares the flow's batch, and with it the flow's
    # trigger nodes and Python code. Restoring the version alone brings none of them back,
    # so neither the flows:USE nor the secrets:USE restore check may count them.
    flow = Graph.objects.create(org=acme, name="Hooked")
    WebhookTriggerNode.objects.create(
        graph=flow,
        node_name="Incoming",
        python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        webhook_trigger=WebhookTrigger.objects.create(path="hooked-path", org=acme),
    )
    secret = secret_service.create(text="sk-bin", org=acme, name="BIN_KEY")
    python_code = PythonCode.objects.create(code='def main(**kwargs):\n    return get_secret("BIN_KEY")\n')
    python_code.secrets.set([secret])
    PythonNode.objects.create(graph=flow, node_name="work", python_code=python_code)
    version = _save_version(flow, "With a trigger")
    flow.delete()
    binned_flow = Graph.all_objects.get(pk=flow.pk)
    binned_version = GraphVersion.all_objects.get(pk=version.pk)
    assert binned_version.soft_delete_batch == binned_flow.soft_delete_batch

    assert TriggerNodeInspector.restore_brings_back_any(binned_flow) is True
    assert SecretCodeInspector.declared_in_restore(binned_flow) == frozenset({secret.pk})
    assert TriggerNodeInspector.restore_brings_back_any(binned_version) is False
    assert SecretCodeInspector.declared_in_restore(binned_version) == frozenset()
