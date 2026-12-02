"""Per-item permissions in the recycle bin, delete previews and purges.

The custom role "Support" may View and create flows by default. Of three flows in the
bin, "Order status" has no own rule, an own rule lets the role edit "Refund bot", and
an own rule with no actions hides "Payroll". A binned item is listed and restored only
for a role that could View it were it restored.
"""

from types import SimpleNamespace

import pytest

from rbac.models import OrganizationUser, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode, StorageFile, WebhookTrigger
from tables.models.graph_models import SubGraphNode, WebhookTriggerNode
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

READ, CREATE, UPDATE, DELETE, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.USE,
)
FLOWS = ResourceType.FLOWS.value
FILES = ResourceType.FILES.value
WEBHOOKS = ResourceType.WEBHOOKS.value
GRAPHS_URL = "/api/graphs/"
TRIGGERS_URL = "/api/webhook-triggers/"
STORAGE_BIN_URL = "/api/storage/recycle-bin/"
MISSING_ID = 999_999


@pytest.fixture
def member_of(django_user_model, acme):
    """Factory: a client of a new member of Acme holding `role`."""

    def _make(role):
        user = django_user_model.objects.create_user(
            email=f"{role.name.lower().replace(' ', '-')}@example.com", password="StrongPass123!"
        )
        OrganizationUser.objects.create(user=user, org=acme, role=role)
        return client_of(user, acme)

    return _make


@pytest.fixture
def support(acme):
    return make_role(acme, "Support", **{FLOWS: int(READ | CREATE)})


@pytest.fixture
def binned_flows(acme, support):
    flows = SimpleNamespace(
        order_status=Graph.objects.create(name="Order status", org=acme),
        refund_bot=Graph.objects.create(name="Refund bot", org=acme),
        payroll=Graph.objects.create(name="Payroll", org=acme),
    )
    give_rule(support, flows.refund_bot, READ | UPDATE)
    give_rule(support, flows.payroll, 0)
    for flow in vars(flows).values():
        move_to_recycle_bin(flow, None)
    return flows


def is_binned(flow):
    return Graph.all_objects.filter(pk=flow.pk, active=False).exists()


def bin_names(response):
    assert response.status_code == 200, response.content
    return sorted(entry["name"] for entry in response.json()["results"])


# ---- flows: list and restore ----


def test_bin_lists_only_items_the_role_could_view(member_of, support, binned_flows):
    response = member_of(support).get(f"{GRAPHS_URL}recycle-bin/")

    assert bin_names(response) == ["Order status", "Refund bot"]


def test_restore_of_a_hidden_binned_flow_is_404(member_of, support, binned_flows):
    client = member_of(support)
    hidden_id = binned_flows.payroll.id

    hidden = client.post(f"{GRAPHS_URL}{hidden_id}/restore/")
    missing = client.post(f"{GRAPHS_URL}{MISSING_ID}/restore/")
    hidden_contents = client.get(f"{GRAPHS_URL}{hidden_id}/recycle-bin-contents/")
    missing_contents = client.get(f"{GRAPHS_URL}{MISSING_ID}/recycle-bin-contents/")
    bulk = f"{GRAPHS_URL}recycle-bin/restore/"
    bulk_hidden = client.post(bulk, {"ids": [binned_flows.order_status.id, hidden_id]}, format="json")
    bulk_missing = client.post(bulk, {"ids": [binned_flows.order_status.id, MISSING_ID]}, format="json")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert (hidden_contents.status_code, hidden_contents.json()) == (404, missing_contents.json())
    assert bulk_hidden.status_code == 404, bulk_hidden.content
    assert bulk_hidden.json() == bulk_missing.json()
    assert is_binned(binned_flows.payroll)
    assert is_binned(binned_flows.order_status)


def test_restore_needs_create_on_the_type(member_of, acme, support, binned_flows):
    viewer = make_role(acme, "Flow viewer", **{FLOWS: int(READ)})

    refused = member_of(viewer).post(f"{GRAPHS_URL}{binned_flows.order_status.id}/restore/")
    restored = member_of(support).post(f"{GRAPHS_URL}{binned_flows.order_status.id}/restore/")

    assert refused.status_code == 403, refused.content
    assert restored.status_code == 200, restored.content
    assert not is_binned(binned_flows.order_status)


def test_rule_applies_again_after_restore(member_of, support, binned_flows):
    client = member_of(support)
    flows = [binned_flows.refund_bot, binned_flows.order_status]

    restored = client.post(
        f"{GRAPHS_URL}recycle-bin/restore/", {"ids": [flow.id for flow in flows]}, format="json"
    )
    actions = [
        client.get(f"{GRAPHS_URL}{flow.id}/").json()["entity_actions_allowed"] for flow in flows
    ]

    assert restored.status_code == 200, restored.content
    assert [sorted(flow_actions) for flow_actions in actions] == [["read", "update"], ["read"]]


# ---- delete previews: a user the caller cannot view is named and blocks ----


@pytest.fixture
def subflow_in_a_hidden_parent(acme, support):
    subflow = Graph.objects.create(name="Lookup", org=acme)
    parent = Graph.objects.create(name="Payroll", org=acme)
    SubGraphNode.objects.create(graph=parent, node_name="lookup", subgraph=subflow)
    give_rule(support, subflow, READ | DELETE)
    give_rule(support, parent, 0)
    return subflow


def test_delete_preview_names_hidden_users_of_the_item(
    member_of, support, subflow_in_a_hidden_parent
):
    subflow = subflow_in_a_hidden_parent

    response = member_of(support).post(
        f"{GRAPHS_URL}bulk-delete/?dry_run=true", {"ids": [subflow.id]}, format="json"
    )

    assert response.status_code == 200, response.content
    assert response.json()["skipped"] == [{"id": subflow.id, "reason": "in_use_restricted"}]
    assert response.json()["usage"][str(subflow.id)] == {
        "blocked": True,
        "by_resource_type": [
            {
                "resource_type": FLOWS,
                "visible_count": 1,
                "visible_sample": [{"resource_type": FLOWS, "id": None, "name": "Payroll"}],
                "truncated": False,
            }
        ],
    }


def test_a_hidden_parent_flow_blocks_deleting_its_subflow(
    member_of, support, subflow_in_a_hidden_parent
):
    subflow = subflow_in_a_hidden_parent

    response = member_of(support).post(
        f"{GRAPHS_URL}bulk-delete/", {"ids": [subflow.id]}, format="json"
    )

    assert response.status_code == 207, response.content
    assert response.json()["deleted_ids"] == []
    assert Graph.objects.filter(pk=subflow.id).exists()


# ---- purge: the computed mask loses what only the purged item gave ----


def test_purging_an_item_drops_its_rule_from_the_computed_mask(
    acme, support, django_capture_on_commit_callbacks
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    give_rule(support, flow, READ | DELETE)
    move_to_recycle_bin(flow, None)

    with django_capture_on_commit_callbacks(execute=True):
        PurgeService.purge(Graph.all_objects.get(pk=flow.pk), actor="test")

    computed = RolePermission.objects.get(role=support, resource_type=FLOWS).allowed_permissions
    assert computed == int(READ | CREATE)


# ---- webhook trigger: a restore reconnects flows, so it asks Run on each ----


def test_restoring_a_webhook_trigger_needs_run_on_every_flow_it_reconnects(
    member_of, acme, mocker
):
    mocker.patch.object(WebhookTriggerService, "register_webhooks", return_value=True)
    trigger = WebhookTrigger.objects.create(path="orders-hook", org=acme, provider_type=None)
    flows = [Graph.objects.create(name=name, org=acme) for name in ("Orders", "Payroll")]
    for flow in flows:
        WebhookTriggerNode.objects.create(
            graph=flow,
            node_name="Incoming",
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        )
    trigger.delete()
    grants = {FLOWS: int(READ | USE), WEBHOOKS: int(READ | CREATE | UPDATE | DELETE)}
    runs_both = make_role(acme, "Dispatcher", **grants)
    hides_one = make_role(acme, "Support", **grants)
    give_rule(hides_one, flows[1], 0)
    url = f"{TRIGGERS_URL}{trigger.id}/restore/"

    refused = member_of(hides_one).post(url)
    still_binned = WebhookTrigger.all_objects.get(pk=trigger.pk).active is False
    restored = member_of(runs_both).post(url)

    assert refused.status_code == 403, refused.content
    assert refused.json()["code"] == "flow_with_trigger_nodes_requires_use_permission"
    assert still_binned
    assert restored.status_code == 200, restored.content


# ---- files: the same listing rule, own, inherited or default ----


def test_binned_file_under_a_hidden_folder_is_not_listed(member_of, acme):
    secret_folder, _, hr_folder, _, _, _, private_file = store(
        acme, "secret/", "secret/a.txt", "hr/", "hr/b.txt", "open.txt", "team/notes.txt",
        "team/private.txt",
    )
    role = make_role(acme, "Files reader", **{FILES: int(READ | CREATE)})
    give_rule(role, secret_folder, 0)
    give_rule(role, hr_folder, 0)
    give_rule(role, private_file, 0)
    # A file binned on its own under a live hidden folder, a hidden folder binned whole
    # (its own rule is in the bin with it), a file with nothing hiding it, and a
    # viewable folder holding a hidden file.
    for path in ("secret/a.txt", "hr/", "open.txt", "team/"):
        StorageFileSync.on_soft_delete(acme.id, path, user=None)
    client = member_of(role)
    hidden = StorageFile.deleted_objects.get(org=acme, path="hr/")

    listed = client.get(STORAGE_BIN_URL)
    hidden_restore = client.post(f"{STORAGE_BIN_URL}restore/", {"ids": [hidden.id]}, format="json")
    missing_restore = client.post(f"{STORAGE_BIN_URL}restore/", {"ids": [MISSING_ID]}, format="json")

    assert bin_names(listed) == ["open.txt", "team/"]
    team = next(entry for entry in listed.json()["results"] if entry["name"] == "team/")
    assert team["contents"] == [{"name": "notes.txt", "kind": "file"}]
    assert (team["hidden_contents"], team["contents_total"]) == ([{"kind": "file", "count": 1}], 2)
    assert hidden_restore.status_code == 404, hidden_restore.content
    assert hidden_restore.json() == missing_restore.json()
