"""Flow files in flow versions: a version stores them, a restore is a save of them.

A version stores the flow's rows and each node's picks. Restoring it is judged as a save
of the flow by the restorer: what it newly allows needs their action, and unticking needs
nothing. A row whose file they cannot view stays as it is now, whatever the version holds,
and the restore says nothing about it. A flow made from a version is a copy: each row
keeps only the actions its creator holds.

`reports/` is a folder: Edit on it needs Edit and Create on everything inside.
"""

import uuid

import pytest
from agents.models import AgentDefinition, Surface, SurfaceStorageItem
from agents.models.surface_models import InlineSurface, InlineSurfaceStorageItem, StorageAccess
from django.utils import timezone
from rest_framework import status

from rbac.models.enums import Permission
from tables.models import (
    Graph,
    GraphStorageFilePermission,
    GraphVersion,
    PythonCode,
    StorageFile,
)
from tables.models.graph_models import (
    AgentNode,
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    PythonNode,
    StartNode,
    TaskNode,
)
from tables.services.storage_service.db_sync import StorageFileSync
from tests.api_tests.test_machine_file_access_ceiling import (  # noqa: F401  -- fixtures
    finance,
    viewer,
    viewer_client,
    viewer_role,
)
from tests.api_tests.graph_version_api_fixtures import save_version
from tests.api_tests.test_flow_file_picks import CODE, PICKS, _python_node
from tests.api_tests.test_node_file_access_lock import (
    CHANGED_CODE,
    _locked_agent_node,
    _locked_decision_table,
    _locked_python_node,
)
from tests.api_tests.test_flow_files_save import (  # noqa: F401  -- fixtures
    _refused_entities,
    _row,
    _saver_client,
    _stored,
    reports,
)
from tests.entity_permission_fixtures import give_rule, store
from tests.error_envelope import error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIST, READ, CREATE, UPDATE = (
    Permission.LIST,
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
)


@pytest.fixture
def flow(acme):
    graph = Graph.objects.create(name="versioned-flow-files", org=acme)
    StartNode.objects.create(graph=graph, variables={})
    return graph


def _set_actions(flow, storage_file, permissions):
    GraphStorageFilePermission.objects.filter(graph=flow, storage_file=storage_file).update(
        permissions=int(permissions)
    )


def _restore(client, version_id, flow):
    flow.refresh_from_db()
    return client.post(
        f"/api/graph-versions/{version_id}/restore/",
        {"save_version": flow.save_version},
        format="json",
    )


@pytest.mark.django_db
def test_a_version_stores_the_flow_files_and_the_picks(django_user_model, acme, flow, reports):
    client, _ = _saver_client(django_user_model, acme, READ)
    node = _python_node(flow)
    node.graph_storage_file_permissions.add(_row(flow, reports, READ))

    version_id = save_version(client=client, graph=flow)

    snapshot = GraphVersion.objects.get(pk=version_id).snapshot
    assert snapshot.get("storage_file_permissions") == [
        {"storage_file": reports.pk, "actions": ["read"]}
    ]
    (python_node,) = [entry for entry in snapshot["nodes"] if entry["node_type"] == "PythonNode"]
    assert python_node.get(PICKS) == [reports.pk]


def _file_ids_under_file_keys(value, under_file_key=False):
    """Every integer of the response found under a key naming storage files, at any depth."""
    if isinstance(value, dict):
        return {
            found
            for key, item in value.items()
            for found in _file_ids_under_file_keys(item, under_file_key or "storage_file" in key)
        }
    if isinstance(value, list):
        return {found for item in value for found in _file_ids_under_file_keys(item, under_file_key)}
    return {value} if under_file_key and isinstance(value, int) else set()


@pytest.mark.django_db
def test_a_version_read_names_viewable_files_by_path_hides_the_others_and_leaves_out_binned_ones(
    django_user_model, acme, flow, reports
):
    client, role = _saver_client(django_user_model, acme, READ)
    salaries, inbox, archive = store(acme, "salaries.csv", "inbox/", "sealed-archive.csv")
    give_rule(role, salaries, 0)
    # A file the reader could not view, binned since the version: judged by its rules as if
    # it were live, so no answer names it.
    give_rule(role, archive, 0)
    _row(flow, archive, READ)
    node = _python_node(flow)
    node.graph_storage_file_permissions.add(
        _row(flow, reports, READ), _row(flow, salaries, READ), _row(flow, inbox, READ)
    )
    version_id = save_version(client=client, graph=flow)
    StorageFile.all_objects.filter(pk=inbox.pk).update(active=False, soft_deleted_at=timezone.now())
    StorageFileSync.on_soft_delete(acme.id, archive.path, user=None)

    response = client.get(f"/api/graph-versions/{version_id}/preview/")
    restore = _restore(client, version_id, flow)

    assert restore.status_code == status.HTTP_200_OK, restore.content
    assert "sealed-archive" not in response.content.decode() + restore.content.decode()

    assert response.status_code == status.HTTP_200_OK, response.content
    snapshot = response.json()["snapshot"]
    assert sorted(
        snapshot.get("storage_file_permissions") or [], key=lambda row: row["storage_file"] is None
    ) == [
        {
            "storage_file": reports.pk,
            "actions": ["read"],
            "reference_names": {"storage_file": "reports/"},
        },
        {
            "storage_file": None,
            "actions": ["read"],
            "reference_names": {"storage_file": "salaries.csv"},
        },
    ]
    (python_node,) = [entry for entry in snapshot["nodes"] if entry["node_type"] == "PythonNode"]
    assert sorted(python_node.get(PICKS) or [], key=lambda pick: pick is None) == [
        reports.pk,
        None,
    ]
    assert salaries.pk not in _file_ids_under_file_keys(response.json())


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("version_rows", "reports_after"),
    [
        # Without the key the restore leaves the flow's rows as they are.
        pytest.param("absent", LIST | READ, id="snapshot-without-the-key"),
        pytest.param([], None, id="snapshot-with-no-rows"),
    ],
)
def test_a_restore_takes_the_rows_only_from_a_snapshot_holding_the_key(
    django_user_model, acme, flow, reports, version_rows, reports_after
):
    client, _ = _saver_client(django_user_model, acme, READ)
    _row(flow, reports, READ)
    version_id = save_version(client=client, graph=flow)
    version = GraphVersion.objects.get(pk=version_id)
    version.snapshot.pop("storage_file_permissions", None)
    if version_rows != "absent":
        version.snapshot["storage_file_permissions"] = version_rows
    version.save(update_fields=["snapshot"])
    _set_actions(flow, reports, LIST | READ)

    response = _restore(client, version_id, flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == ({} if reports_after is None else {reports.pk: int(reports_after)})


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("restorer_file_actions", "in_version", "now", "allowed"),
    [
        pytest.param(READ, READ | UPDATE, READ, False, id="tick-edit-without-it"),
        pytest.param(READ, READ, READ | UPDATE, True, id="untick-edit-without-it"),
        pytest.param(
            READ | CREATE | UPDATE, READ | UPDATE, READ, True, id="tick-edit-holding-edit-and-create"
        ),
    ],
)
def test_a_restore_ticks_a_cell_only_for_a_restorer_holding_it_and_unticks_it_for_anyone(
    django_user_model, acme, flow, reports, restorer_file_actions, in_version, now, allowed
):
    client, _ = _saver_client(django_user_model, acme, restorer_file_actions)
    _row(flow, reports, in_version)
    version_id = save_version(client=client, graph=flow)
    _set_actions(flow, reports, now)

    response = _restore(client, version_id, flow)

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert _stored(flow) == {reports.pk: int(in_version)}
    else:
        assert _refused_entities(response) == {("file", reports.pk, "reports")}
        assert _stored(flow) == {reports.pk: int(now)}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("restorer_file_actions", "allowed"),
    [
        pytest.param(READ, False, id="restorer-without-edit-on-the-row"),
        pytest.param(READ | CREATE | UPDATE, True, id="restorer-holding-the-nodes-access"),
    ],
)
def test_a_restore_changes_a_locked_nodes_code_only_for_a_restorer_holding_its_access(
    django_user_model, acme, flow, reports, restorer_file_actions, allowed
):
    client, _ = _saver_client(django_user_model, acme, restorer_file_actions)
    locked = _locked_python_node(flow, reports, finance=None)
    version_id = save_version(client=client, graph=flow)
    # Since the version, a holder of `reports/` changed the node's code.
    PythonCode.objects.filter(pk=locked.node.python_code_id).update(code=CHANGED_CODE["code"])

    response = _restore(client, version_id, flow)

    restored_code = PythonNode.objects.get(graph=flow).python_code.code
    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert restored_code == CODE["code"]
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert error_codes(response.json()) == ["entity_permission_denied"]
        assert restored_code == CHANGED_CODE["code"]


def _locked_agent_node_content(flow, reports, finance):
    _locked_agent_node(flow, reports, finance)

    def content():
        node = AgentNode.objects.get(graph=flow)
        return (
            node.node_name,
            sorted(node.surface_list.values_list("pk", flat=True)),
            sorted(node.tasks.values_list("name", "order", "instructions")),
        )

    return content


def _locked_task_node_content(flow, reports, finance):
    _row(flow, finance.folder, READ | UPDATE)
    TaskNode.objects.create(
        graph=flow, node_name="summarize", instructions="Summarize the quarter."
    ).surface_list.set([finance.surface])

    def content():
        node = TaskNode.objects.get(graph=flow)
        return (
            node.node_name,
            node.instructions,
            sorted(node.surface_list.values_list("pk", flat=True)),
        )

    return content


def _locked_decision_table_content(flow, reports, finance):
    table = _locked_decision_table(flow, reports, prompt_keys=("p1", "p2"))
    for name in ("first", "second"):
        ClassificationConditionGroupSection.objects.create(
            id=uuid.uuid4(), classification_decision_table_node=table, name=name
        )
    # Each group points at a section and a prompt of its own.
    for order, route_code, section_name, prompt_key in (
        (1, "a", "first", "p1"),
        (2, "b", "second", "p2"),
    ):
        ClassificationConditionGroup.objects.create(
            classification_decision_table_node=table,
            group_name=f"group {route_code}",
            order=order,
            route_code=route_code,
            section=table.sections.get(name=section_name),
            prompt=table.prompt_configs.get(prompt_key=prompt_key),
        )

    def content():
        node = ClassificationDecisionTableNode.objects.get(graph=flow)
        return (
            node.node_name,
            node.pre_python_code.code,
            sorted(node.pre_graph_storage_file_permissions.values_list("storage_file_id", flat=True)),
            sorted(node.prompt_configs.values_list("prompt_key", "prompt_text")),
            sorted(node.sections.values_list("name", flat=True)),
            sorted(
                node.condition_groups.values_list(
                    "group_name", "order", "route_code", "section__name", "prompt__prompt_key"
                )
            ),
        )

    return content


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_locked_node",
    [
        pytest.param(_locked_agent_node_content, id="agent-node"),
        pytest.param(_locked_task_node_content, id="task-node"),
        pytest.param(_locked_decision_table_content, id="decision-table"),
    ],
)
def test_a_restore_passes_a_locked_node_it_leaves_unchanged(
    django_user_model, acme, flow, reports, finance, make_locked_node
):
    # The restorer may view every file but edit none, so the node is locked for them; the
    # restore rewrites the flow's nodes, and the unchanged locked node must not read as changed.
    client, _ = _saver_client(django_user_model, acme, READ)
    locked_content = make_locked_node(flow, reports, finance)
    other = PythonNode.objects.create(
        graph=flow, node_name="other", python_code=PythonCode.objects.create(**CODE)
    )
    content_before = locked_content()
    version_id = save_version(client=client, graph=flow)
    PythonCode.objects.filter(pk=other.python_code_id).update(code=CHANGED_CODE["code"])

    response = _restore(client, version_id, flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert locked_content() == content_before
    assert PythonNode.objects.get(graph=flow, node_name="other").python_code.code == CODE["code"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("hidden_in_version", "hidden_now"),
    [
        pytest.param(READ, READ | UPDATE, id="version-holds-other-actions"),
        pytest.param(None, READ | UPDATE, id="version-holds-no-row-of-it"),
        pytest.param(READ, None, id="flow-holds-no-row-of-it"),
    ],
)
def test_a_restore_leaves_a_row_the_restorer_cannot_view_as_it_is_and_says_nothing_of_it(
    django_user_model, acme, flow, reports, hidden_in_version, hidden_now
):
    client, role = _saver_client(django_user_model, acme, READ)
    (salaries,) = store(acme, "salaries.csv")
    give_rule(role, salaries, 0)
    _row(flow, reports, READ)
    if hidden_in_version is not None:
        _row(flow, salaries, hidden_in_version)
    version_id = save_version(client=client, graph=flow)
    # Since the version: a viewable row changed, which the restore takes back, and the
    # hidden row has other actions than the version holds, is new, or is gone.
    _set_actions(flow, reports, LIST | READ)
    if hidden_now is None:
        GraphStorageFilePermission.objects.filter(graph=flow, storage_file=salaries).delete()
    elif hidden_in_version is None:
        _row(flow, salaries, hidden_now)
    else:
        _set_actions(flow, salaries, hidden_now)

    response = _restore(client, version_id, flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {
        reports.pk: int(READ),
        **({} if hidden_now is None else {salaries.pk: int(hidden_now)}),
    }
    assert "salaries" not in response.content.decode()
    assert response.json()["warnings"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "hidden_row_added_since_the_version",
    [
        pytest.param(True, id="hidden-row-added-since-stays"),
        pytest.param(False, id="hidden-row-removed-since-stays-removed"),
    ],
)
def test_a_restore_leaves_a_hidden_row_of_a_nodes_own_surface_as_it_is_now(
    django_user_model, acme, flow, hidden_row_added_since_the_version
):
    # No Flow files row covers the file, so the node gets nothing from the hidden row in
    # this flow and is not locked for the restorer.
    client, role = _saver_client(django_user_model, acme, READ)
    (salaries,) = store(acme, "salaries.csv")
    give_rule(role, salaries, 0)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    own_surface = InlineSurface.objects.create(task_node=node)

    def add_hidden_row():
        InlineSurfaceStorageItem.objects.create(
            inline_surface=own_surface, storage_file=salaries, can_view=StorageAccess.ALLOW
        )

    if not hidden_row_added_since_the_version:
        add_hidden_row()
    version_id = save_version(client=client, graph=flow)
    if hidden_row_added_since_the_version:
        add_hidden_row()
    else:
        InlineSurfaceStorageItem.objects.filter(inline_surface=own_surface).delete()

    response = _restore(client, version_id, flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert InlineSurfaceStorageItem.objects.filter(
        inline_surface__task_node__graph=flow, storage_file=salaries
    ).exists() is hidden_row_added_since_the_version
    assert "salaries" not in response.content.decode()
    assert response.json()["warnings"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "surface_shown",
    [
        pytest.param(True, id="surface-the-restorer-is-shown"),
        pytest.param(False, id="surface-owned-by-an-agent-hidden-from-the-restorer"),
    ],
)
def test_a_restore_refused_by_a_surface_hidden_from_the_restorer_names_no_file(
    viewer_client, acme, flow, finance, surface_shown
):
    # "Files viewer" (Surfaces Read, Files View, no Agents permission) restores a version
    # holding an agent node deleted since. Its surface alone gives Delete on
    # "finance/salaries.csv", which the restorer may view but not delete, so the restore is
    # refused. When the surface is owned by an agent hidden from the restorer, the refusal
    # must not tell them what that surface gives.
    owner_agent = None if surface_shown else AgentDefinition.objects.create(org=acme, name="Clerk")
    surface = Surface.objects.create(org=acme, name="Clerk files", owner_agent=owner_agent)
    SurfaceStorageItem.objects.create(
        surface=surface,
        storage_file=finance.salaries,
        can_view=StorageAccess.ALLOW,
        can_delete=StorageAccess.ALLOW,
    )
    _row(flow, finance.folder, READ | Permission.DELETE)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([surface])
    version_id = save_version(client=viewer_client, graph=flow)
    node.delete()

    response = _restore(viewer_client, version_id, flow)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_codes(response.json()) == ["entity_permission_denied"]
    assert not AgentNode.objects.filter(graph=flow).exists()
    context = error_context(response.json())
    named_files = [entity["id"] for entity in context["denied_entities"]]
    detail = response.json()["errors"][0]["detail"]
    if surface_shown:
        assert named_files == [finance.salaries.pk]
        assert 'Delete on the file "finance/salaries.csv"' in detail
    else:
        assert "Delete" not in detail
        assert finance.salaries.pk not in named_files
        assert context["has_hidden_denied_entities"] is True
        assert "salaries.csv" not in response.content.decode()


@pytest.mark.django_db
def test_a_flow_made_from_a_version_keeps_only_the_actions_its_creator_holds(
    django_user_model, acme, flow, reports
):
    client, _ = _saver_client(django_user_model, acme, READ)
    _row(flow, reports, READ | UPDATE)
    version_id = save_version(client=client, graph=flow)

    response = client.post(f"/api/graph-versions/{version_id}/create-graph/")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert _stored(response.data["graph_id"]) == {reports.pk: int(READ)}
