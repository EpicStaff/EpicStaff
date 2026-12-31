"""Nodes picking rows of their flow's Flow files, through the flow's bulk save.

A code node (Python, Webhook Trigger, decision table) gets what the flow's Flow files allow
at and under each row it picks: the row's own ticks and those of the rows inside a picked
folder. A File Extractor or Audio node gets only View. Picking is a grant: to add a pick the
saver must hold every action the node newly gets from it. On the wire a pick is the id of
the row's storage file, in `graph_storage_file_permissions`.
"""

import pytest
from rest_framework import status

from rbac.models.enums import Permission
from tables.models import PythonCode
from tables.models.graph_models import FileExtractorNode, PythonNode
from tests.api_tests.test_flow_files_save import (  # noqa: F401  -- fixtures
    _bulk_save,
    _refused_entities,
    _row,
    _saver_client,
    _stored,
    flow,
    reports,
)
from tests.concurrent_saves import second_save_meets_the_first_uncommitted
from tests.entity_permission_fixtures import give_rule, store
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
EVERY_FILE_ACTION = READ | CREATE | UPDATE | DELETE
CODE = {"code": "def main(): return 1", "entrypoint": "main"}
PICKS = "graph_storage_file_permissions"


def _python_node(flow):
    return PythonNode.objects.create(
        graph=flow, node_name="code", python_code=PythonCode.objects.create(**CODE)
    )


def _python_node_item(node, picks):
    return {
        "id": node.pk,
        "graph": node.graph_id,
        "node_name": node.node_name,
        "python_code": CODE,
        PICKS: picks,
    }


def _file_extractor_node(flow):
    return FileExtractorNode.objects.create(graph=flow, node_name="extract")


def _file_extractor_node_item(node, picks):
    return {"id": node.pk, "graph": node.graph_id, "node_name": node.node_name, PICKS: picks}


PYTHON = ("python_node_list", _python_node, _python_node_item)
FILE_EXTRACTOR = ("file_extractor_node_list", _file_extractor_node, _file_extractor_node_item)


def _picks(node):
    node.refresh_from_db()
    return sorted(node.graph_storage_file_permissions.values_list("storage_file_id", flat=True))


# ---- who may pick -------------------------------------------------------------------


PICK_REFUSED = (
    'You can\'t use "reports/" in this node: '
    "your role lacks Edit on it or on something inside it."
)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("node_kind", "file_actions", "allowed", "refusal_detail"),
    [
        pytest.param(PYTHON, READ, False, PICK_REFUSED, id="code-node-saver-without-edit"),
        # Edit on a folder row means changing files and adding new ones: it needs Create too.
        pytest.param(PYTHON, READ | UPDATE, False, None, id="code-node-saver-without-create"),
        pytest.param(
            PYTHON, EVERY_FILE_ACTION, True, None, id="code-node-saver-with-every-action"
        ),
        pytest.param(FILE_EXTRACTOR, READ, True, None, id="file-extractor-saver-with-view-only"),
    ],
)
def test_a_pick_needs_what_the_node_gets_from_the_row(
    django_user_model, acme, flow, reports, node_kind, file_actions, allowed, refusal_detail
):
    list_key, make_node, node_item = node_kind
    client, _ = _saver_client(django_user_model, acme, file_actions)
    _row(flow, reports, READ | UPDATE)
    node = make_node(flow)

    response = _bulk_save(client, flow, **{list_key: [node_item(node, [reports.pk])]})

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert _picks(node) == [reports.pk]
    else:
        assert _refused_entities(response) == {("file", reports.pk, "reports")}
        if refusal_detail is not None:
            assert response.json()["errors"][0]["detail"].startswith(refusal_detail)
        assert _picks(node) == []


@pytest.mark.django_db
def test_a_folder_pick_needs_what_the_rows_inside_it_give_the_node(
    django_user_model, acme, flow, reports
):
    # "reports/" allows View, which the saver holds; the row of "q1.csv" inside it also
    # allows Edit, which they lack. Picking the folder gives the node both.
    client, _ = _saver_client(django_user_model, acme, READ)
    (q1,) = store(acme, "reports/q1.csv")
    _row(flow, reports, READ)
    _row(flow, q1, READ | UPDATE)
    node = _python_node(flow)

    response = _bulk_save(client, flow, python_node_list=[_python_node_item(node, [reports.pk])])

    # Told on the picked folder or on the file inside it, both of which the saver can view.
    assert _refused_entities(response) in (
        {("file", q1.pk, "q1.csv")},
        {("file", reports.pk, "reports")},
        {("file", q1.pk, "q1.csv"), ("file", reports.pk, "reports")},
    )
    assert _picks(node) == []


@pytest.mark.django_db
def test_a_node_created_with_a_pick_needs_what_it_gets_from_the_row(
    django_user_model, acme, flow, reports
):
    # A paste creates nodes with their picks: judged like a pick added to a stored node.
    client, _ = _saver_client(django_user_model, acme, READ)
    _row(flow, reports, READ | UPDATE)

    response = _bulk_save(
        client,
        flow,
        python_node_list=[
            {"graph": flow.pk, "node_name": "pasted", "python_code": CODE, PICKS: [reports.pk]}
        ],
    )

    assert _refused_entities(response) == {("file", reports.pk, "reports")}
    assert not PythonNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "sent_picks", [pytest.param([None], id="echoed-as-read"), pytest.param([], id="omitted")]
)
def test_a_pick_the_saver_cannot_view_survives_their_save_and_reads_as_hidden(
    django_user_model, acme, flow, sent_picks
):
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    (hidden,) = store(acme, "salaries.csv")
    give_rule(role, hidden, 0)
    node = _python_node(flow)
    node.graph_storage_file_permissions.add(_row(flow, hidden, READ))

    response = _bulk_save(client, flow, python_node_list=[_python_node_item(node, sent_picks)])

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _picks(node) == [hidden.pk]
    detail = client.get(f"/api/graphs/{flow.pk}/")
    assert detail.status_code == status.HTTP_200_OK, detail.content
    (node_as_read,) = detail.json()["python_node_list"]
    assert node_as_read[PICKS] == [None]


# ---- what may be picked -------------------------------------------------------------


@pytest.mark.django_db
def test_a_pick_of_a_file_that_is_not_a_row_of_the_flow_is_a_validation_error(
    django_user_model, acme, flow
):
    client, _ = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    (not_in_flow_files,) = store(acme, "other.csv")
    node = _python_node(flow)

    response = _bulk_save(
        client, flow, python_node_list=[_python_node_item(node, [not_in_flow_files.pk])]
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert any(
        attr is not None and attr.startswith(f"python_node_list.0.{PICKS}")
        for attr in details_by_attr(response.json())
    ), response.content
    assert _picks(node) == []


@pytest.mark.django_db
def test_a_row_added_and_picked_in_the_same_save_is_stored_with_the_pick(
    django_user_model, acme, flow, reports
):
    client, _ = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    node = _python_node(flow)

    response = _bulk_save(
        client,
        flow,
        storage_file_permissions=[{"storage_file": reports.pk, "actions": ["read"]}],
        python_node_list=[_python_node_item(node, [reports.pk])],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {reports.pk: int(READ)}
    assert _picks(node) == [reports.pk]


# ---- two saves at once --------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_pick_waiting_on_a_save_that_unticks_edit_is_judged_against_the_row_it_left(
    django_user_model, acme, flow, reports
):
    # The row has View and Edit; the picker holds only View, so their pick is allowed only
    # once the first save has unticked Edit. Two bulk saves of one flow cannot meet (the
    # second one's save_version is stale), so the pick is the node's own save.
    unticker, _ = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    picker, _ = _saver_client(django_user_model, acme, READ)
    _row(flow, reports, READ | UPDATE)
    node = _python_node(flow)

    first, second = second_save_meets_the_first_uncommitted(
        lambda: _bulk_save(
            unticker,
            flow,
            storage_file_permissions=[{"storage_file": reports.pk, "actions": ["read"]}],
        ),
        lambda: picker.patch(
            f"/api/pythonnodes/{node.pk}/", {PICKS: [reports.pk]}, format="json"
        ),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_200_OK, second.content
    assert _stored(flow) == {reports.pk: int(READ)}
    assert _picks(node) == [reports.pk]
