"""Sessions follow their flow into the recycle bin: hidden while it is binned, back on restore, gone on purge.

A session keeps its `graph` link when the flow is binned, and every user-facing read filters on
`graph.active` (src/django_app/tables/models/session_models.py `SessionQuerySet.visible`): the
session detail, get-updates, the list, the status counts, the messages and the session export all
answer as if the session did not exist (404, or an empty list). Restoring the flow
(`POST /api/graphs/<id>/restore/`) brings every session back with its messages. Purging it
(`DELETE /api/graphs/<id>/purge/`, superadmin with a login, never an API key) deletes the flow's
sessions first (tables/services/recycle_bin/purge_hooks.py). The API cannot read a purged row,
so "gone" is shown by the flow leaving the bin: nothing can restore it, and so nothing brings the
sessions back.
"""

from dataclasses import dataclass

import pytest

from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.flows import create_python_flow, run_flow_and_wait, wait_for_graph_end
from helpers.sessions import delete_flow, listed_ids, restore_flow

RUN_TIMEOUT_SECONDS = 180
FLOW_INPUTS = {"a": 2, "b": 3}
SESSIONS_PER_FLOW = 2


@dataclass(frozen=True)
class FlowWithSessions:
    graph_id: int
    session_ids: list[int]
    message_counts: dict[int, int]


@pytest.fixture
def flow_with_sessions(user_client: ApiClient) -> FlowWithSessions:
    flow = create_python_flow(user_client, f"e2e-session-bin-{unique_suffix()}")
    session_ids = []
    message_counts = {}
    for _ in range(SESSIONS_PER_FLOW):
        run = run_flow_and_wait(user_client, flow.graph_id, FLOW_INPUTS, RUN_TIMEOUT_SECONDS)
        assert run.status == "end", run
        session_ids.append(run.session_id)
        message_counts[run.session_id] = len(wait_for_graph_end(user_client, run.session_id, RUN_TIMEOUT_SECONDS))
    return FlowWithSessions(flow.graph_id, session_ids, message_counts)


def message_count(client: ApiClient, session_id: int) -> int:
    return client.get("/api/graph-session-messages/", params={"session_id": session_id}).json()["count"]


def assert_sessions_hidden(client: ApiClient, flow: FlowWithSessions) -> None:
    for session_id in flow.session_ids:
        client.get(f"/api/sessions/{session_id}/", expect=404)
        client.get(f"/api/sessions/{session_id}/get-updates/", expect=404)
        assert message_count(client, session_id) == 0
    # The list's `graph_id` filter accepts only flows outside the bin (400 for a binned one), so the
    # unfiltered list and counts are checked instead.
    assert not set(flow.session_ids) & listed_ids(client)
    assert str(flow.graph_id) not in client.get("/api/sessions/statuses/").json()


def test_sessions_of_a_binned_flow_are_hidden_and_come_back_on_restore(
    user_client: ApiClient, superadmin_client: ApiClient, flow_with_sessions: FlowWithSessions
) -> None:
    flow = flow_with_sessions
    delete_flow(user_client, flow.graph_id)

    assert_sessions_hidden(user_client, flow)
    # Exporting a hidden session is refused like exporting a missing one.
    assert_error(
        superadmin_client.post(
            "/api/sessions/export-jobs/", json={"ids": [flow.session_ids[0]]}, expect=None
        ),
        404,
        "export_entities_not_found",
    )

    restore_flow(user_client, flow.graph_id)

    assert listed_ids(user_client, graph_id=flow.graph_id) == set(flow.session_ids)
    for session_id in flow.session_ids:
        assert user_client.get(f"/api/sessions/{session_id}/").json()["status"] == "end"
        assert user_client.get(f"/api/sessions/{session_id}/get-updates/").json() == {"status": "end"}
        assert message_count(user_client, session_id) == flow.message_counts[session_id]
    # The flow is counted again. Not the number itself: the counts endpoint caps each status at 1
    # (see test_session_filters.py::test_status_counts_per_flow).
    counts = user_client.get("/api/sessions/statuses/", params={"graph_id": flow.graph_id}).json()
    assert set(counts) == {str(flow.graph_id)} and set(counts[str(flow.graph_id)]) == {"end"}


def test_purging_the_flow_deletes_its_sessions(
    user_client: ApiClient,
    superadmin_client: ApiClient,
    other_org_superadmin_client: ApiClient,
    flow_with_sessions: FlowWithSessions,
) -> None:
    flow = flow_with_sessions
    purge_path = f"/api/graphs/{flow.graph_id}/purge/"
    delete_flow(user_client, flow.graph_id)

    # Only a superadmin with a login purges; another organization's superadmin finds nothing.
    user_client.delete(purge_path, expect=403)
    other_org_superadmin_client.delete(purge_path, expect=404)
    assert_sessions_hidden(user_client, flow)

    superadmin_client.delete(purge_path, expect=204)

    assert_sessions_hidden(user_client, flow)
    user_client.get(f"/api/graphs/{flow.graph_id}/", expect=404)
    # The flow has left the bin: a restore finds nothing, so the sessions cannot come back.
    user_client.post(f"/api/graphs/{flow.graph_id}/restore/", expect=404)
    superadmin_client.delete(purge_path, expect=404)
    assert_sessions_hidden(superadmin_client, flow)
