"""Flow versions in the recycle bin: deleted alone or with their flow, listed in their own tab,
named in their flow's contents, and restored into their flow's history.

A version whose flow is in the bin comes back as a new flow made from its snapshot, with the
version moved into that flow's history; versions of one binned flow restored together share
one new flow. Making that flow needs the same flows:USE and secrets:USE as creating a flow
from the version in Version history.

The lifecycle, cross-org, paging and "Deleted by" checks every bin gets run on the
`flow_version` case in recycle_bin_cases.CASES.
"""

import pytest

from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import FlowWithTriggerNodesRequiresUsePermissionError
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion, PythonCode, WebhookTrigger
from tables.models.graph_models import PythonNode, TaskNode, WebhookTriggerNode
from tables.services.secrets import secret_service
from tests.api_tests.recycle_bin_cases import FLOW_VERSIONS_BIN_URL, FLOW_VERSIONS_URL, FLOWS_URL
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.user_summary_helpers import expected_user_summary

BINNED_FLOW_NOTICE = "A new flow. Its flow is in the recycle bin."
WRITE = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE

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


def _flow_with_nodes_and_versions(org, name: str, *, tasks: int, python_nodes: int, versions: int) -> Graph:
    flow = Graph.objects.create(org=org, name=name)
    for index in range(tasks):
        TaskNode.objects.create(graph=flow, node_name=f"task {index}")
    for index in range(python_nodes):
        PythonNode.objects.create(
            graph=flow,
            node_name=f"python {index}",
            python_code=PythonCode.objects.create(code="def main(**kwargs):\n    return 1\n"),
        )
    for index in range(versions):
        _save_version(flow, f"Version {index}")
    return flow


def test_flow_entry_counts_its_nodes_and_versions_per_kind(acme_admin_client, acme):
    flow = _flow_with_nodes_and_versions(acme, "Orders", tasks=3, python_nodes=1, versions=3)
    assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204

    entry = _bin(acme_admin_client, FLOWS_URL)[0]

    # The tab shows the nodes and the versions in their own columns: one count per kind,
    # versions last, and together they are the whole contents_total.
    assert entry["contents_counts"] == [
        {"kind": "task", "count": 3},
        {"kind": "python", "count": 1},
        {"kind": "flow_version", "count": 3},
    ]
    assert entry["contents_total"] == 7


def test_flow_entry_without_versions_has_no_version_count(acme_admin_client, acme):
    flow = _flow_with_nodes_and_versions(acme, "Orders", tasks=2, python_nodes=0, versions=0)
    assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204

    entry = _bin(acme_admin_client, FLOWS_URL)[0]

    assert entry["contents_counts"] == [{"kind": "task", "count": 2}]


def test_contents_filter_counts_a_flows_nodes_not_its_versions(acme_admin_client, acme):
    only_versions = _flow_with_nodes_and_versions(acme, "Only versions", tasks=0, python_nodes=0, versions=2)
    with_nodes = _flow_with_nodes_and_versions(acme, "With nodes", tasks=1, python_nodes=0, versions=2)
    for flow in (only_versions, with_nodes):
        assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204

    some = _bin_ids_filtered(acme_admin_client, "some")
    none = _bin_ids_filtered(acme_admin_client, "none")

    # The versions come back with the flow, yet the filter is the Nodes column's.
    assert (some, none) == ([with_nodes.pk], [only_versions.pk])


def _bin_ids_filtered(client, contents: str) -> list[int]:
    return [entry["id"] for entry in _results(client.get(f"{FLOWS_URL}recycle-bin/", {"contents": contents}))]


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


# ── a version whose flow is in the bin comes back as a new flow ──────────────


def _bin_ids(client, list_url) -> list[int]:
    return [entry["id"] for entry in _bin(client, list_url)]


def _add_webhook_trigger_node(flow: Graph) -> None:
    WebhookTriggerNode.objects.create(
        graph=flow,
        node_name="Incoming",
        python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        webhook_trigger=WebhookTrigger.objects.create(path=f"{flow.name.lower()}-path", org=flow.org),
    )


def _add_secret_code_node(flow: Graph) -> None:
    secret = secret_service.create(text="sk-bin", org=flow.org, name="BIN_KEY")
    python_code = PythonCode.objects.create(code='def main(**kwargs):\n    return get_secret("BIN_KEY")\n')
    python_code.secrets.set([secret])
    PythonNode.objects.create(graph=flow, node_name="reads a secret", python_code=python_code)


def _restoring_client(custom_role_client, org, *, flows_use: bool, secrets_use: bool, name: str):
    """A member who may restore flows from the bin, with or without flows:USE and secrets:USE."""
    flows = WRITE | Permission.USE if flows_use else WRITE
    secrets = Permission.READ | Permission.USE if secrets_use else Permission.READ
    return custom_role_client(
        org,
        {ResourceType.FLOWS: flows, ResourceType.WEBHOOKS: flows, ResourceType.SECRETS: secrets},
        name,
    )


def test_restore_with_binned_flow_creates_a_flow_and_moves_the_version(acme_admin_client, acme):
    flow = Graph.objects.create(org=acme, name="Orders")
    version = _save_version(flow, "Before launch")
    # Renamed after the version was saved: the new flow is named from the snapshot.
    flow.name = "Orders renamed"
    flow.save()
    assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204

    response = acme_admin_client.post(f"{FLOW_VERSIONS_BIN_URL}{version.pk}/restore/")

    assert response.status_code == 200, response.content
    created_flow = response.json()["created_flow"]
    assert created_flow["id"] != flow.pk
    # Named the way "Create flow from version" names a flow made from this version.
    assert created_flow["name"] == "Orders from Before launch"
    assert Graph.objects.get(pk=created_flow["id"]).name == "Orders from Before launch"
    assert _history(acme_admin_client, Graph.objects.get(pk=created_flow["id"])) == {version.pk}
    assert _bin_ids(acme_admin_client, FLOWS_URL) == [flow.pk]
    assert _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL) == []


@pytest.mark.parametrize(
    ("add_node", "flows_use", "secrets_use", "denied_code"),
    [
        pytest.param(
            _add_webhook_trigger_node,
            False,
            True,
            FlowWithTriggerNodesRequiresUsePermissionError.default_code,
            id="trigger-node-needs-flows-use",
        ),
        pytest.param(
            _add_secret_code_node,
            True,
            False,
            # Use is asked on each secret the snapshot's code declares, as a reference.
            EntityPermissionDeniedError.default_code,
            id="secret-code-needs-secrets-use",
        ),
    ],
)
def test_restore_with_binned_flow_needs_use_for_what_the_snapshot_recreates(
    acme_admin_client, custom_role_client, acme, add_node, flows_use, secrets_use, denied_code
):
    flow = Graph.objects.create(org=acme, name="Hooked")
    add_node(flow)
    version = _save_version(flow, "Recreates a guarded node")
    assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204
    flows_before = Graph.all_objects.count()
    client = _restoring_client(
        custom_role_client, acme, flows_use=flows_use, secrets_use=secrets_use, name="bin-restorer"
    )

    response = client.post(f"{FLOW_VERSIONS_BIN_URL}{version.pk}/restore/")

    assert response.status_code == 403, response.content
    assert response.json()["errors"][0]["code"] == denied_code
    assert Graph.all_objects.count() == flows_before
    assert _bin_ids(acme_admin_client, FLOW_VERSIONS_BIN_URL) == [version.pk]
    assert _bin_ids(acme_admin_client, FLOWS_URL) == [flow.pk]


def test_restore_of_version_skips_batch_trigger_and_secret_checks(
    acme_admin_client, custom_role_client, acme
):
    # Binned with its flow, the version shares the flow's batch, and with it the trigger node
    # and secret code added after the version was saved. Restoring the version recreates only
    # its snapshot, which has neither, so a member without flows:USE or secrets:USE may do it.
    flow = Graph.objects.create(org=acme, name="Hooked")
    PythonNode.objects.create(
        graph=flow,
        node_name="work",
        python_code=PythonCode.objects.create(code="def main(**kwargs):\n    return 1\n"),
    )
    version = _save_version(flow, "Before the trigger")
    _add_webhook_trigger_node(flow)
    _add_secret_code_node(flow)
    assert acme_admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204
    client = _restoring_client(
        custom_role_client, acme, flows_use=False, secrets_use=False, name="bin-restorer"
    )
    # The same member may not bring the flow itself back: its batch holds both.
    assert client.post(f"{FLOWS_URL}{flow.pk}/restore/").status_code == 403

    response = client.post(f"{FLOW_VERSIONS_BIN_URL}{version.pk}/restore/")

    assert response.status_code == 200, response.content
    assert response.json()["created_flow"] is not None
    assert _bin_ids(acme_admin_client, FLOW_VERSIONS_BIN_URL) == []


def test_bulk_restore_makes_one_flow_per_binned_flow(acme_admin_client, acme):
    binned_flow = Graph.objects.create(org=acme, name="Orders")
    first = _save_version(binned_flow, "First")
    second = _save_version(binned_flow, "Second")
    binned_flow.name = "Orders final"
    binned_flow.save()
    newest = _save_version(binned_flow, "Third")
    live_flow = Graph.objects.create(org=acme, name="Billing")
    live_version = _save_version(live_flow, "Billing v1")
    assert acme_admin_client.delete(f"{FLOW_VERSIONS_URL}{live_version.pk}/").status_code == 204
    assert acme_admin_client.delete(f"{FLOWS_URL}{binned_flow.pk}/").status_code == 204
    flows_before = Graph.all_objects.count()

    response = acme_admin_client.post(
        f"{FLOW_VERSIONS_BIN_URL}recycle-bin/restore/",
        {"ids": [first.pk, second.pk, newest.pk, live_version.pk]},
        format="json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["failed"] == []
    created = {item["id"]: item["created_flow"] for item in body["restored"]}
    assert set(created) == {first.pk, second.pk, newest.pk, live_version.pk}
    assert created[live_version.pk] is None
    assert created[first.pk] == created[second.pk] == created[newest.pk]
    # Named after the newest version's snapshot, the way "Create flow from version" names it.
    assert created[newest.pk]["name"] == "Orders final from Third"
    assert Graph.all_objects.count() == flows_before + 1
    new_flow = Graph.objects.get(pk=created[newest.pk]["id"])
    assert _history(acme_admin_client, new_flow) == {first.pk, second.pk, newest.pk}
    assert _history(acme_admin_client, live_flow) == {live_version.pk}
    assert _bin_ids(acme_admin_client, FLOWS_URL) == [binned_flow.pk]
    assert _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL) == []


def test_restore_all_names_the_new_flow_after_the_newest_version_not_the_last_deleted(
    acme_admin_client, acme
):
    binned_flow = Graph.objects.create(org=acme, name="Orders")
    oldest = _save_version(binned_flow, "First")
    binned_flow.name = "Orders final"
    binned_flow.save()
    newest = _save_version(binned_flow, "Second")
    # The newest version goes to the bin first, the oldest later with its flow: the most
    # recently deleted one is the oldest.
    assert acme_admin_client.delete(f"{FLOW_VERSIONS_URL}{newest.pk}/").status_code == 204
    assert acme_admin_client.delete(f"{FLOWS_URL}{binned_flow.pk}/").status_code == 204

    response = acme_admin_client.post(
        f"{FLOW_VERSIONS_BIN_URL}recycle-bin/restore/", {"all": True}, format="json"
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["failed"] == []
    created = {item["id"]: item["created_flow"] for item in body["restored"]}
    assert created[oldest.pk] == created[newest.pk]
    assert created[newest.pk]["name"] == "Orders final from Second"
    new_flow = Graph.objects.get(pk=created[newest.pk]["id"])
    assert _history(acme_admin_client, new_flow) == {oldest.pk, newest.pk}


def test_entry_says_its_flow_is_in_the_bin(acme_admin_client, acme):
    binned_flow = Graph.objects.create(org=acme, name="Binned")
    with_binned_flow = _save_version(binned_flow, "Its flow is binned")
    live_flow = Graph.objects.create(org=acme, name="Live")
    with_live_flow = _save_version(live_flow, "Its flow is live")
    acme_admin_client.delete(f"{FLOW_VERSIONS_URL}{with_live_flow.pk}/")
    acme_admin_client.delete(f"{FLOWS_URL}{binned_flow.pk}/")

    entries = {entry["id"]: entry for entry in _bin(acme_admin_client, FLOW_VERSIONS_BIN_URL)}

    assert entries[with_binned_flow.pk]["owner_in_bin"] is True
    notice = next(
        detail for detail in entries[with_binned_flow.pk]["details"] if detail["label"] == "Comes back as"
    )
    assert (notice["value"], notice["format"]) == (BINNED_FLOW_NOTICE, "notice")
    assert entries[with_live_flow.pk]["owner_in_bin"] is False
    # The flow is named by id whether it is live or in the bin.
    assert entries[with_binned_flow.pk]["owner_id"] == binned_flow.pk
    assert entries[with_live_flow.pk]["owner_id"] == live_flow.pk
    assert "Comes back as" not in {detail["label"] for detail in entries[with_live_flow.pk]["details"]}
