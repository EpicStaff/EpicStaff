"""Saving, restoring or binning a flow whose sessions wait for approval asks first.

Without `stop_waiting_sessions` the change is refused with the number of waiting sessions
and nothing changes; with it the change is made and those sessions are stopped.
"""

import pytest
from rest_framework import status

from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion, PythonNode, Session
from tests.human_approval_helpers import flow_with_start, org_client, python_node, save_flow
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

FLOW_CHANGED_REASON = "Flow changed while waiting for approval"
PYTHON_CODE = {"code": "def main(): return 2", "entrypoint": "main", "libraries": []}


@pytest.fixture
def editor(admin_acme, acme):
    return org_client(admin_acme, acme)


@pytest.fixture
def flow(acme):
    graph, _ = flow_with_start(acme, "Refunds")
    python_node(graph, "Pay out", 1)
    # The version a restore goes back to, made before the test reads the flow's state.
    GraphVersioningService().save_version(graph, name="v1")
    graph.refresh_from_db()
    return graph


@pytest.fixture
def waiting_sessions(flow):
    return [
        Session.objects.create(graph=flow, status=Session.SessionStatus.WAIT_FOR_USER, variables={})
        for _ in range(2)
    ]


def _save(editor, graph, flag: dict):
    node = PythonNode.objects.get(graph=graph)
    return save_flow(
        editor,
        graph,
        python_node_list=[
            {"id": node.id, "graph": graph.id, "node_name": "Renamed", "python_code": PYTHON_CODE}
        ],
        **flag,
    )


def _restore(editor, graph, flag: dict):
    version = GraphVersion.objects.get(graph=graph)
    graph.refresh_from_db()
    return editor.post(
        f"/api/graph-versions/{version.id}/restore/",
        {"save_version": graph.save_version, **flag},
        format="json",
    )


def _query(flag: dict) -> str:
    return "?stop_waiting_sessions=true" if flag else ""


def _delete(editor, graph, flag: dict):
    return editor.delete(f"/api/graphs/{graph.id}/{_query(flag)}")


def _delete_by_uuid(editor, graph, flag: dict):
    return editor.delete(f"/api/graphs/uuid/{graph.uuid}/{_query(flag)}")


def _bulk_delete(editor, graph, flag: dict):
    return editor.post(f"/api/graphs/bulk-delete/{_query(flag)}", {"ids": [graph.id]}, format="json")


CHANGES = [
    pytest.param(_save, status.HTTP_200_OK, id="save"),
    pytest.param(_restore, status.HTTP_200_OK, id="version-restore"),
    pytest.param(_delete, status.HTTP_204_NO_CONTENT, id="bin"),
    pytest.param(_delete_by_uuid, status.HTTP_204_NO_CONTENT, id="bin-by-uuid"),
    pytest.param(_bulk_delete, status.HTTP_200_OK, id="bulk-bin"),
]


def _flow_state(graph: Graph) -> tuple:
    stored = Graph.objects.filter(pk=graph.pk).values_list("save_version", flat=True).first()
    return stored, sorted(PythonNode.objects.filter(graph_id=graph.pk).values_list("node_name", flat=True))


def _statuses(sessions) -> list[str]:
    return [Session.objects.get(pk=session.pk).status for session in sessions]


@pytest.mark.django_db
@pytest.mark.parametrize(("change", "done_status"), CHANGES)
def test_without_the_flag_the_change_is_refused_with_the_count(
    editor, flow, waiting_sessions, change, done_status
):
    state_before = _flow_state(flow)

    response = change(editor, flow, {})

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    (item,) = response.json()["errors"]
    assert item["code"] == "waiting_sessions_exist"
    assert item["context"]["count"] == 2
    assert _flow_state(flow) == state_before
    assert _statuses(waiting_sessions) == ["wait_for_user", "wait_for_user"]


@pytest.mark.django_db
@pytest.mark.parametrize(("change", "done_status"), CHANGES)
def test_with_the_flag_the_change_is_made_and_the_sessions_are_stopped(
    editor, flow, waiting_sessions, change, done_status
):
    state_before = _flow_state(flow)

    response = change(editor, flow, {"stop_waiting_sessions": True})

    assert response.status_code == done_status, response.content
    assert _flow_state(flow) != state_before
    for session in waiting_sessions:
        session.refresh_from_db()
        assert session.status == Session.SessionStatus.STOP
        assert session.status_data["reason"] == FLOW_CHANGED_REASON


@pytest.mark.django_db
def test_an_invalid_save_is_refused_as_invalid_even_with_waiting_sessions(
    editor, flow, waiting_sessions
):
    response = save_flow(
        editor,
        flow,
        python_node_list=[{"graph": flow.id, "node_name": "Broken", "python_code": {"entrypoint": "main"}}],
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert _statuses(waiting_sessions) == ["wait_for_user", "wait_for_user"]


@pytest.mark.django_db
def test_the_bulk_delete_dry_run_reports_the_waiting_sessions(editor, flow, waiting_sessions):
    response = editor.post("/api/graphs/bulk-delete/?dry_run=true", {"ids": [flow.id]}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["usage"][str(flow.id)]["waiting_sessions"] == 2
    assert Graph.objects.filter(pk=flow.pk).exists()
