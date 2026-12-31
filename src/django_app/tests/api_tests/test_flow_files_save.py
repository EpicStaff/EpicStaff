"""Flow files through the flow's bulk save and the flow's detail.

A flow's Flow files are rows of storage files and folders, each with the actions the flow
may take on it (List, View, Edit, Delete; on the wire `list`, `read`, `update`, `delete`).
A save is judged by what the flow can do before and after it, per file and action: an
item's own row decides it, else the nearest folder row above it, and only a ticked action
gives anything. What the save newly allows (ticking a cell, or removing a row that closed
a file under a folder that allows it) needs the saver's matching action on the file, or on
the folder and everything inside it. Unticking and closing need nothing. A row whose file
the saver cannot view is never changed by their save.
"""

from types import SimpleNamespace

import pytest
from django.db.models import Max
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, GraphStorageFilePermission, PythonCode, StorageFile
from tables.models.graph_models import PythonNode
from tests.entity_permission_fixtures import (
    client_of,
    give_rule,
    make_role,
    store,
    without_digits,
)
from tests.error_envelope import details_by_attr, error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIST, READ, CREATE, UPDATE, DELETE = (
    Permission.LIST,
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
EVERY_FILE_ACTION = READ | CREATE | UPDATE | DELETE
EVERY_FLOW_ACTION = (
    Permission.READ
    | Permission.CREATE
    | Permission.UPDATE
    | Permission.DELETE
    | Permission.EXPORT
    | Permission.USE
)


def _saver_client(django_user_model, org, file_actions):
    """A member who may do everything on flows and `file_actions` on every storage file."""
    role = make_role(
        org,
        f"Files {int(file_actions)}",
        **{
            ResourceType.FLOWS.value: int(EVERY_FLOW_ACTION),
            ResourceType.FILES.value: int(file_actions),
        },
    )
    user = django_user_model.objects.create_user(
        email=f"saver-{int(file_actions)}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org), role


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="flow-files-flow", org=acme)


@pytest.fixture
def reports(acme):
    return store(acme, "reports/")[0]


def _bulk_save(client, flow, **payload):
    flow.refresh_from_db()
    return client.post(
        reverse("graphs-save-flow", args=[flow.pk]),
        {"save_version": flow.save_version, **payload},
        format="json",
    )


def _row(flow, storage_file, permissions):
    return GraphStorageFilePermission.objects.create(
        graph=flow, storage_file=storage_file, permissions=int(permissions)
    )


def _stored(flow):
    """`{storage_file_id: permissions}` of the flow's live rows."""
    return dict(
        GraphStorageFilePermission.objects.filter(graph=flow).values_list(
            "storage_file_id", "permissions"
        )
    )


def _refused_entities(response):
    """The 403 is the per-item refusal; the items it names, without the action."""
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_codes(body) == ["entity_permission_denied"]
    return {
        (entity["entity_type"], entity["id"], entity["name"])
        for entity in error_context(body)["denied_entities"]
    }


# ---- who may change a cell or a row ---------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored", "sent_actions", "allowed", "stored_after"),
    [
        pytest.param(LIST | READ, [["list", "read", "update"]], False, None, id="tick-edit"),
        pytest.param(
            LIST | READ | UPDATE, [["list", "read"]], True, LIST | READ, id="untick-edit"
        ),
        pytest.param(LIST | READ | UPDATE, [], True, None, id="remove-row"),
    ],
)
def test_saver_without_edit_may_untick_it_or_remove_the_row_but_not_tick_it(
    django_user_model, acme, flow, reports, stored, sent_actions, allowed, stored_after
):
    # Unticking, and removing a row with no folder row above it, only close: they need
    # nothing, whoever ticked the action. Ticking gives it.
    client, _ = _saver_client(django_user_model, acme, READ)
    _row(flow, reports, stored)

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[
            {"storage_file": reports.pk, "actions": actions} for actions in sent_actions
        ],
    )

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert _stored(flow) == ({} if stored_after is None else {reports.pk: int(stored_after)})
    else:
        assert _refused_entities(response) == {("file", reports.pk, "reports")}
        assert _stored(flow) == {reports.pk: int(stored)}


@pytest.fixture
def general_folder(acme):
    """The folder "general_folder/" holding the file "theory.txt" and the folder "private/"."""
    folder, theory, private, payroll = store(
        acme,
        "general_folder/",
        "general_folder/theory.txt",
        "general_folder/private/",
        "general_folder/private/payroll.csv",
    )
    return SimpleNamespace(folder=folder, theory=theory, private=private, payroll=payroll)


@pytest.mark.django_db
@pytest.mark.parametrize("closed", ["theory", "private"], ids=["file", "folder"])
def test_removing_a_row_that_closes_an_item_needs_what_the_folder_above_then_gives_it(
    django_user_model, acme, flow, general_folder, closed
):
    # "general_folder/" allows List, View and Edit; the item's own row ticks nothing, so
    # it is closed. Removing that row hands the item the folder's actions. The saver holds
    # View but not Edit on "theory.txt", and cannot view "payroll.csv" inside "private/":
    # each removal opens something they lack. The refusal never names "payroll.csv".
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    give_rule(role, general_folder.theory, READ)
    give_rule(role, general_folder.payroll, 0)
    closed_item = getattr(general_folder, closed)
    _row(flow, general_folder.folder, LIST | READ | UPDATE)
    _row(flow, closed_item, 0)

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[
            {"storage_file": general_folder.folder.pk, "actions": ["list", "read", "update"]}
        ],
    )

    assert _refused_entities(response) == {("file", closed_item.pk, closed_item.name)}
    assert "payroll" not in response.content.decode()
    assert _stored(flow) == {general_folder.folder.pk: int(LIST | READ | UPDATE), closed_item.pk: 0}


@pytest.mark.django_db
def test_a_row_added_inside_a_folder_with_the_ticks_it_inherits_needs_nothing(
    django_user_model, acme, flow, general_folder
):
    # The editor adds a row for a file by copying what the folder above gives it: nothing
    # the flow can do changes, so the saver needs no action, here Edit they lack.
    client, _ = _saver_client(django_user_model, acme, READ)
    _row(flow, general_folder.folder, LIST | READ | UPDATE)
    inherited = ["list", "read", "update"]

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[
            {"storage_file": general_folder.folder.pk, "actions": inherited},
            {"storage_file": general_folder.theory.pk, "actions": inherited},
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {
        general_folder.folder.pk: int(LIST | READ | UPDATE),
        general_folder.theory.pk: int(LIST | READ | UPDATE),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("file_actions", "allowed"),
    [
        pytest.param(READ | UPDATE, False, id="edit-without-create"),
        pytest.param(READ | CREATE | UPDATE, True, id="edit-and-create"),
    ],
)
def test_edit_on_a_folder_needs_edit_and_create(
    django_user_model, acme, flow, reports, file_actions, allowed
):
    client, _ = _saver_client(django_user_model, acme, file_actions)

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[{"storage_file": reports.pk, "actions": ["read", "update"]}],
    )

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert _stored(flow) == {reports.pk: int(READ | UPDATE)}
    else:
        assert _refused_entities(response) == {("file", reports.pk, "reports")}
        assert _stored(flow) == {}


@pytest.mark.django_db
def test_list_and_view_need_only_view(django_user_model, acme, flow):
    client, _ = _saver_client(django_user_model, acme, READ)
    report = store(acme, "report.csv")[0]

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[{"storage_file": report.pk, "actions": ["list", "read"]}],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {report.pk: int(LIST | READ)}


@pytest.mark.django_db
def test_folder_with_a_file_inside_the_saver_cannot_edit_is_refused_naming_the_folder_only(
    django_user_model, acme, flow, reports
):
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    (inside,) = store(acme, "reports/salaries-q1.csv")
    give_rule(role, inside, 0)

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[{"storage_file": reports.pk, "actions": ["update"]}],
    )

    assert _refused_entities(response) == {("file", reports.pk, "reports")}
    assert "salaries-q1" not in response.content.decode()
    assert response.json()["errors"][0]["attr"] == "storage_file_permissions"
    assert response.json()["errors"][0]["detail"].startswith(
        'You can\'t give this flow Edit on the folder "reports/": '
        "your role lacks Edit on something inside it."
    )
    assert _stored(flow) == {}


@pytest.mark.django_db
@pytest.mark.parametrize(("closed_files", "saved"), [(3, True), (60, False)], ids=["few", "many"])
def test_closing_rows_under_a_picked_folder_are_measured_in_the_picking_node(
    django_user_model, acme, flow, reports, settings, closed_files, saved
):
    # A code node picks "reports/"; the save adds rows ticking nothing for files inside
    # it. Each closes a file inside the open folder, a place in the node's credential:
    # sixty do not fit, and the save is refused, not the node's run.
    settings.STORAGE_BUCKET_NAME = "epicstaff"
    settings.STORAGE_TEMPORARY_POLICY_MAX_BYTES = 4096
    client, _ = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    picked = _row(flow, reports, READ)
    node = PythonNode.objects.create(
        graph=flow,
        node_name="code",
        python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
    )
    node.graph_storage_file_permissions.add(picked)
    invoices = store(
        acme, *(f"reports/invoice-{index:04}-signed-copy.pdf" for index in range(closed_files))
    )

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[
            {"storage_file": reports.pk, "actions": ["read"]},
            *({"storage_file": invoice.pk, "actions": []} for invoice in invoices),
        ],
    )

    if saved:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert _stored(flow) == {
            reports.pk: int(READ),
            **{invoice.pk: 0 for invoice in invoices},
        }
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert error_codes(response.json()) == ["temporary_policy_too_large"]
        assert _stored(flow) == {reports.pk: int(READ)}


# ---- rows the save must not touch ---------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(lambda hidden: [], id="omitted"),
        pytest.param(
            lambda hidden: [
                {"storage_file": None, "actions": ["list", "read", "update", "delete"]}
            ],
            id="echoed-as-read",
        ),
    ],
)
def test_a_row_the_saver_cannot_view_survives_their_save_and_reads_as_hidden(
    django_user_model, acme, flow, reports, payload
):
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    (hidden,) = store(acme, "salaries.csv")
    give_rule(role, hidden, 0)
    _row(flow, hidden, LIST | READ)

    response = _bulk_save(client, flow, storage_file_permissions=payload(hidden))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {hidden.pk: int(LIST | READ)}
    # A row the reader can view is read with its file's path; a hidden one with its name.
    _row(flow, reports, READ)
    detail = client.get(f"/api/graphs/{flow.pk}/")
    assert detail.status_code == status.HTTP_200_OK, detail.content
    rows = detail.json()["storage_file_permissions"]
    assert sorted(rows, key=lambda row: row["storage_file"] is None) == [
        {
            "storage_file": reports.pk,
            "actions": ["read"],
            "reference_names": {"storage_file": "reports/"},
        },
        {
            "storage_file": None,
            "actions": ["list", "read"],
            "reference_names": {"storage_file": "salaries.csv"},
        },
    ]


@pytest.mark.django_db
def test_a_save_without_flow_files_leaves_the_rows_unchanged(
    django_user_model, acme, flow, reports
):
    client, _ = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    _row(flow, reports, LIST | READ | UPDATE)

    response = _bulk_save(client, flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {reports.pk: int(LIST | READ | UPDATE)}


# ---- validation ---------------------------------------------------------------------


def _hidden_file(case):
    """A file of the saver's organization that their own rule hides from them."""
    (hidden,) = store(case.acme, "salaries.csv")
    give_rule(case.role, hidden, 0)
    return hidden


def _unknown_file(case):
    return [{"storage_file": _unknown_file_id(), "actions": ["read"]}]


def _unknown_file_id():
    return StorageFile.all_objects.aggregate(Max("id"))["id__max"] + 1000


def _file_of_another_organization(case):
    return [{"storage_file": store(case.beta, "beta.csv")[0].pk, "actions": ["read"]}]


def _hidden_file_that_is_a_row(case):
    hidden = _hidden_file(case)
    _row(case.flow, hidden, LIST | READ)
    return [{"storage_file": hidden.pk, "actions": ["list", "read", "update", "delete"]}]


def _hidden_file_that_is_not_a_row(case):
    return [{"storage_file": _hidden_file(case).pk, "actions": ["read"]}]


def _same_file_twice(case):
    return [
        {"storage_file": case.reports.pk, "actions": ["read"]},
        {"storage_file": case.reports.pk, "actions": ["list"]},
    ]


def _unknown_action(case):
    return [{"storage_file": case.reports.pk, "actions": ["execute"]}]


def _entry_without_the_storage_file_key(case):
    _row(case.flow, case.reports, LIST | READ)
    return [{"actions": ["read"]}]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("payload", "answered_like_an_unknown_file"),
    [
        pytest.param(_unknown_file, True, id="unknown-file"),
        pytest.param(_file_of_another_organization, True, id="file-of-another-organization"),
        pytest.param(_hidden_file_that_is_a_row, True, id="hidden-file-that-is-a-row"),
        pytest.param(_hidden_file_that_is_not_a_row, True, id="hidden-file-that-is-not-a-row"),
        pytest.param(_same_file_twice, False, id="same-file-twice"),
        pytest.param(_unknown_action, False, id="unknown-action"),
        pytest.param(
            _entry_without_the_storage_file_key, False, id="entry-without-the-storage-file-key"
        ),
    ],
)
def test_invalid_flow_files_are_a_validation_error(
    django_user_model, acme, beta, flow, reports, payload, answered_like_an_unknown_file
):
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    case = SimpleNamespace(acme=acme, beta=beta, flow=flow, reports=reports, role=role)
    rows = payload(case)
    stored_before = _stored(flow)

    response = _bulk_save(client, flow, storage_file_permissions=rows)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert any(
        attr is not None and attr.split(".")[0] == "storage_file_permissions"
        for attr in details_by_attr(response.json())
    ), response.content
    assert _stored(flow) == stored_before
    if answered_like_an_unknown_file:
        unknown = _bulk_save(
            client,
            flow,
            storage_file_permissions=[{**rows[0], "storage_file": _unknown_file_id()}],
        )
        assert without_digits(response) == without_digits(unknown)
