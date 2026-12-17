"""Per-item permissions in the recycle bin, delete previews and purges.

The custom role "Support" may View and create flows by default. Of three flows in the
bin, "Order status" has no own rule, an own rule lets the role edit "Refund bot", and
an own rule with no actions hides "Payroll". A binned item is listed and restored only
for a role that could View it were it restored.
"""

import uuid
from types import SimpleNamespace

import pytest
from django.utils import timezone

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import _file_rules
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser, Role, RoleFileEntityPermission, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion, PythonCode, StorageFile, WebhookTrigger
from tables.models.graph_models import SubGraphNode, WebhookTriggerNode
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.storage_service.access import StoragePathAccess
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.storage_service.recycle_bin import StorageRecycleBinService
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.error_envelope import error_codes, error_context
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
FLOW_VERSIONS_BIN_URL = "/api/flow-versions-bin/"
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


# ---- flow versions: a binned version follows its flow ----


@pytest.fixture
def binned_versions(acme, support):
    """A binned version of a live flow per rule: none (View only), View and Edit, hidden."""
    flows = SimpleNamespace(
        order_status=Graph.objects.create(name="Order status", org=acme),
        refund_bot=Graph.objects.create(name="Refund bot", org=acme),
        payroll=Graph.objects.create(name="Payroll", org=acme),
    )
    give_rule(support, flows.refund_bot, READ | UPDATE)
    give_rule(support, flows.payroll, 0)
    versions = SimpleNamespace(
        **{
            name: GraphVersioningService().save_version(flow, name=f"{flow.name} v1")
            for name, flow in vars(flows).items()
        }
    )
    for version in vars(versions).values():
        move_to_recycle_bin(version, None)
    return versions


def is_binned_version(version):
    return not GraphVersion.objects.filter(pk=version.pk).exists()


def test_binned_version_of_a_hidden_flow_is_unlisted_and_404(member_of, support, binned_versions):
    client = member_of(support)
    hidden_id = binned_versions.payroll.id

    listed = client.get(f"{FLOW_VERSIONS_BIN_URL}recycle-bin/")
    hidden_contents = client.get(f"{FLOW_VERSIONS_BIN_URL}{hidden_id}/recycle-bin-contents/")
    missing_contents = client.get(f"{FLOW_VERSIONS_BIN_URL}{MISSING_ID}/recycle-bin-contents/")
    hidden_restore = client.post(f"{FLOW_VERSIONS_BIN_URL}{hidden_id}/restore/")
    missing_restore = client.post(f"{FLOW_VERSIONS_BIN_URL}{MISSING_ID}/restore/")

    assert listed.status_code == 200, listed.content
    assert {entry["id"] for entry in listed.json()["results"]} == {
        binned_versions.order_status.id,
        binned_versions.refund_bot.id,
    }
    assert (hidden_contents.status_code, hidden_contents.json()) == (404, missing_contents.json())
    assert (hidden_restore.status_code, hidden_restore.json()) == (404, missing_restore.json())
    assert is_binned_version(binned_versions.payroll)


def test_restoring_a_binned_version_needs_edit_on_its_flow(member_of, support, binned_versions):
    client = member_of(support)

    view_only = client.post(f"{FLOW_VERSIONS_BIN_URL}{binned_versions.order_status.id}/restore/")
    with_edit = client.post(f"{FLOW_VERSIONS_BIN_URL}{binned_versions.refund_bot.id}/restore/")

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == [
        {
            "entity_type": "flow",
            "id": binned_versions.order_status.graph_id,
            "name": "Order status",
            "action": "update",
        }
    ]
    assert is_binned_version(binned_versions.order_status)
    assert with_edit.status_code == 200, with_edit.content
    assert not is_binned_version(binned_versions.refund_bot)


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
    trigger = WebhookTrigger.objects.create(path="orders-hook", org=acme)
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
    # Views "Orders" without Run on it; "Payroll" is hidden.
    runs_neither = make_role(acme, "Support", **grants)
    give_rule(runs_neither, flows[0], READ)
    give_rule(runs_neither, flows[1], 0)
    url = f"{TRIGGERS_URL}{trigger.id}/restore/"

    refused = member_of(runs_neither).post(url)
    still_binned = WebhookTrigger.all_objects.get(pk=trigger.pk).active is False
    restored = member_of(runs_both).post(url)

    assert refused.status_code == 403, refused.content
    assert error_codes(refused.json())[0] == "trigger_nodes_require_use_permission"
    assert error_context(refused.json())["denied_entities"] == [
        {"entity_type": "flow", "id": flows[0].id, "name": "Orders", "action": "use"}
    ]
    assert error_context(refused.json())["has_hidden_denied_entities"] is True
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


@pytest.fixture(params=["listed-rules", "nearest-rule-subquery"])
def file_rule_expression(request, monkeypatch):
    """Judge files by each of the two expressions: the CASE over the role's rules, and the
    subquery used past the rule ceiling."""
    if request.param == "nearest-rule-subquery":
        monkeypatch.setattr(_file_rules, "_CASE_RULE_CEILING", 0)


def bin_purgeable_by(role, org):
    """The paths of the storage bin entries a quota purge may take for a holder of `role`."""
    effective = EffectivePermissions.from_role(Role.objects.get(pk=role.pk))
    access = StoragePathAccess(EntityPermissionResolver(effective, org.id))
    entries = access.purgeable(StorageRecycleBinService.top_level(org.id))
    return sorted(entries.values_list("path", flat=True))


@pytest.mark.usefixtures("file_rule_expression")
def test_a_binned_folder_does_not_take_the_rule_of_a_new_folder_at_its_path(member_of, acme):
    """The role sees no files by default; its own rule lets it view and delete a new "reports"
    folder made after the old one was binned. The old one comes back as "reports #2"."""
    store(acme, "reports/", "reports/q1.csv")
    StorageFileSync.on_soft_delete(acme.id, "reports/", user=None)
    (new_reports,) = store(acme, "reports/")
    role = make_role(acme, "Files uploader", **{FILES: int(CREATE)})
    give_rule(role, new_reports, READ | DELETE)
    client = member_of(role)
    binned = StorageFile.deleted_objects.get(org=acme, path="reports/")

    listed = client.get(STORAGE_BIN_URL)
    contents = client.get(f"{STORAGE_BIN_URL}{binned.id}/contents/")
    missing_contents = client.get(f"{STORAGE_BIN_URL}{MISSING_ID}/contents/")
    restore = client.post(f"{STORAGE_BIN_URL}restore/", {"ids": [binned.id]}, format="json")
    missing_restore = client.post(
        f"{STORAGE_BIN_URL}restore/", {"ids": [MISSING_ID]}, format="json"
    )

    assert bin_names(listed) == []
    assert contents.status_code == 404, contents.content
    assert contents.json() == missing_contents.json()
    assert restore.status_code == 404, restore.content
    assert restore.json() == missing_restore.json()
    assert bin_purgeable_by(role, acme) == []
    assert StorageFile.deleted_objects.filter(org=acme, path="reports/").exists()


@pytest.mark.usefixtures("file_rule_expression")
def test_a_binned_folder_rule_does_not_reach_another_batch_at_its_path(member_of, acme):
    """"team" was binned with the role's View rule on it, made again and binned again
    without one: only the first comes back viewable, so only it is listed."""
    first_team, _ = store(acme, "team/", "team/a.txt")
    role = make_role(acme, "Files uploader", **{FILES: int(CREATE)})
    give_rule(role, first_team, READ)
    StorageFileSync.on_soft_delete(acme.id, "team/", user=None)
    store(acme, "team/", "team/b.txt")
    StorageFileSync.on_soft_delete(acme.id, "team/", user=None)

    listed = member_of(role).get(STORAGE_BIN_URL)

    assert listed.status_code == 200, listed.content
    assert [(entry["id"], entry["contents"]) for entry in listed.json()["results"]] == [
        (first_team.id, [{"name": "a.txt", "kind": "file"}])
    ]


def test_storage_restore_needs_create_in_every_folder_it_comes_back_to(member_of, acme):
    """The role views files by default and may create only in "in"."""
    _, far_file, in_folder, in_file, _, out_file = store(
        acme, "far/", "far/z.txt", "in/", "in/y.txt", "out/", "out/x.txt"
    )
    role = make_role(acme, "Files reader", **{FILES: int(READ)})
    give_rule(role, in_folder, READ | CREATE)
    for binned in (far_file, in_file, out_file):
        StorageFileSync.on_soft_delete(acme.id, binned.path, user=None)

    response = member_of(role).post(
        f"{STORAGE_BIN_URL}restore/",
        {"ids": [far_file.id, in_file.id, out_file.id]},
        format="json",
    )

    assert response.status_code == 403, response.content
    denied = [(entry["name"], entry["action"]) for entry in error_context(response.json())["denied_entities"]]
    assert denied == [("far", "create"), ("out", "create")]
    assert StorageFile.deleted_objects.filter(org=acme).count() == 3


def test_quota_purge_keeps_a_folder_holding_a_file_the_caller_cannot_delete(acme):
    """The role may view and delete files by default; its own rule lets it only view
    "docs/secret.txt", which went to the bin with its folder."""
    _, secret, _ = store(acme, "docs/", "docs/secret.txt", "old.txt")
    role = make_role(acme, "Files cleaner", **{FILES: int(READ | DELETE)})
    give_rule(role, secret, READ)
    for path in ("docs/", "old.txt"):
        StorageFileSync.on_soft_delete(acme.id, path, user=None)

    assert bin_purgeable_by(role, acme) == ["old.txt"]


@pytest.mark.parametrize(
    "new_folder_view_rule",
    [pytest.param(False, id="no-stored-folder"), pytest.param(True, id="new-folder-that-views")],
)
@pytest.mark.usefixtures("file_rule_expression")
def test_a_file_binned_before_its_hidden_folder_stays_hidden(member_of, acme, new_folder_view_rule):
    """The role may view, create and delete files by default; its own rule 0 hides "secret".
    "secret/a.txt" was binned on its own, then "secret" itself, its rule going with it. With
    a new "secret" the role may view, both folder rules count above "a.txt", strictly."""
    secret_folder, a_file = store(acme, "secret/", "secret/a.txt")
    role = make_role(acme, "Files keeper", **{FILES: int(READ | CREATE | DELETE)})
    give_rule(role, secret_folder, 0)
    StorageFileSync.on_soft_delete(acme.id, "secret/a.txt", user=None)
    StorageFileSync.on_soft_delete(acme.id, "secret/", user=None)
    if new_folder_view_rule:
        (new_secret,) = store(acme, "secret/")
        give_rule(role, new_secret, READ | DELETE)
    client = member_of(role)

    listed = client.get(STORAGE_BIN_URL)
    restore = client.post(f"{STORAGE_BIN_URL}restore/", {"ids": [a_file.id]}, format="json")
    missing_restore = client.post(
        f"{STORAGE_BIN_URL}restore/", {"ids": [MISSING_ID]}, format="json"
    )

    assert bin_names(listed) == []
    assert restore.status_code == 404, restore.content
    assert restore.json() == missing_restore.json()
    assert bin_purgeable_by(role, acme) == []


@pytest.mark.usefixtures("file_rule_expression")
def test_a_binned_folder_of_another_batch_never_widens_access(member_of, acme):
    """The role may only create files. "reports" went to the bin with the role's rule
    letting it view and delete it; "a.txt" was then put into a new "reports" and binned
    on its own. A restore brings "a.txt" back into the stored folder, never the old one."""
    (old_reports,) = store(acme, "reports/")
    role = make_role(acme, "Files uploader", **{FILES: int(CREATE)})
    give_rule(role, old_reports, READ | DELETE)
    StorageFileSync.on_soft_delete(acme.id, "reports/", user=None)
    store(acme, "reports/", "reports/a.txt")
    StorageFileSync.on_soft_delete(acme.id, "reports/a.txt", user=None)
    a_file = StorageFile.deleted_objects.get(org=acme, path="reports/a.txt")
    client = member_of(role)

    listed = client.get(STORAGE_BIN_URL)
    restore = client.post(f"{STORAGE_BIN_URL}restore/", {"ids": [a_file.id]}, format="json")
    missing_restore = client.post(
        f"{STORAGE_BIN_URL}restore/", {"ids": [MISSING_ID]}, format="json"
    )

    # The old folder itself is the role's to see; "a.txt" is not.
    assert bin_names(listed) == ["reports/"]
    assert restore.status_code == 404, restore.content
    assert restore.json() == missing_restore.json()
    assert bin_purgeable_by(role, acme) == ["reports/"]


def test_a_role_with_hundreds_of_binned_folder_rules_lists_the_bin(member_of, acme):
    """Every rule on a binned folder narrows the rows binned below it: 500 of them still
    make one statement the bin can run."""
    role = make_role(acme, "Archivist", **{FILES: int(READ)})
    folders = StorageFile.all_objects.bulk_create(
        StorageFile(
            org=acme,
            path=f"archive-{number}/",
            name=f"archive-{number}",
            item_type="folder",
            parent_path="",
            active=False,
            soft_delete_batch=uuid.uuid4(),
            soft_deleted_at=timezone.now(),
        )
        for number in range(500)
    )
    RoleFileEntityPermission.objects.bulk_create(
        RoleFileEntityPermission(role=role, storage_file=folder, permissions=int(READ))
        for folder in folders
    )

    response = member_of(role).get(STORAGE_BIN_URL)

    assert response.status_code == 200, response.content[:500]
    assert response.json()["count"] == 500
