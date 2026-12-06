"""Session list filters, status counts and deletes through the API.

`GET /api/sessions/` (src/django_app/tables/filters.py `SessionFilter`): `graph_id`, `graph_name`
(comma separated, exact names), `status` (comma separated), `trigger_type` (comma separated),
`is_test_run`, `id_search` (substring of the id), `created_at_after` / `created_at_before`
(inclusive) and `limit`. `GET /api/sessions/statuses/` counts per flow and status. Deleting is
`DELETE /api/sessions/<id>/` or `POST /api/sessions/bulk_delete/` `{"ids": [...]}` (flows: delete).

The tests share `session_dataset` (three flows, five sessions). Other tests' sessions live in the
same organization, so a filter that does not name the dataset's flows is checked by membership
(ours are in or out) and by every returned row matching it, not by the whole result.
"""

import pytest

from fixtures.sessions import SUCCESS_INPUTS, SessionDataset
from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow, run_flow_and_wait, start_session
from helpers.payloads import start_end_flow_save_payload
from helpers.sessions import list_sessions, listed_ids

RUN_TIMEOUT_SECONDS = 180


def test_flow_id_filter_returns_only_that_flows_sessions(
    superadmin_client: ApiClient, session_dataset: SessionDataset
) -> None:
    assert listed_ids(superadmin_client, graph_id=session_dataset.mixed_flow.graph_id) == set(
        session_dataset.mixed_ids
    )
    assert listed_ids(superadmin_client, graph_id=session_dataset.plain_flow.graph_id) == {
        session_dataset.plain_ended_id
    }


def test_flow_name_filter_takes_several_names(superadmin_client: ApiClient, session_dataset: SessionDataset) -> None:
    mixed_name, plain_name, _ = session_dataset.flow_names

    ids = listed_ids(superadmin_client, graph_name=f"{mixed_name},{plain_name}")

    assert ids == {*session_dataset.mixed_ids, session_dataset.plain_ended_id}
    assert listed_ids(superadmin_client, graph_name=plain_name) == {session_dataset.plain_ended_id}


def test_status_filter(superadmin_client: ApiClient, session_dataset: SessionDataset) -> None:
    graph_id = session_dataset.mixed_flow.graph_id

    assert listed_ids(superadmin_client, graph_id=graph_id, status="error") == {session_dataset.failed_id}
    assert listed_ids(superadmin_client, graph_id=graph_id, status="end") == {
        session_dataset.first_ended_id,
        session_dataset.second_ended_id,
    }
    assert listed_ids(superadmin_client, graph_id=graph_id, status="error,end") == set(session_dataset.mixed_ids)

    errored = list_sessions(superadmin_client, status="error")
    assert session_dataset.failed_id in {row["id"] for row in errored}
    assert {row["status"] for row in errored} == {"error"}


def test_trigger_type_and_test_run_filters(superadmin_client: ApiClient, session_dataset: SessionDataset) -> None:
    names = ",".join(session_dataset.flow_names)
    python_ids = {*session_dataset.mixed_ids, session_dataset.plain_ended_id}

    assert listed_ids(superadmin_client, graph_name=names, trigger_type="manual") == python_ids
    assert listed_ids(superadmin_client, graph_name=names, trigger_type="telegram") == {session_dataset.telegram_id}
    assert listed_ids(superadmin_client, graph_name=names, trigger_type="manual,telegram") == session_dataset.all_ids
    assert listed_ids(superadmin_client, graph_name=names, is_test_run="true") == {session_dataset.telegram_id}
    assert listed_ids(superadmin_client, graph_name=names, is_test_run="false") == python_ids

    telegram_rows = list_sessions(superadmin_client, trigger_type="telegram")
    assert session_dataset.telegram_id in {row["id"] for row in telegram_rows}
    assert {row["trigger"]["trigger_type"] for row in telegram_rows} == {"telegram"}


def test_created_at_range_is_inclusive_and_open_ended(
    superadmin_client: ApiClient, session_dataset: SessionDataset
) -> None:
    graph_id = session_dataset.mixed_flow.graph_id
    first, second, third = (
        superadmin_client.get(f"/api/sessions/{session_id}/").json()["created_at"]
        for session_id in session_dataset.mixed_ids
    )

    assert listed_ids(superadmin_client, graph_id=graph_id, created_at_after=second) == {
        session_dataset.second_ended_id,
        session_dataset.failed_id,
    }
    assert listed_ids(superadmin_client, graph_id=graph_id, created_at_before=second) == {
        session_dataset.first_ended_id,
        session_dataset.second_ended_id,
    }
    assert listed_ids(
        superadmin_client, graph_id=graph_id, created_at_after=second, created_at_before=second
    ) == {session_dataset.second_ended_id}
    assert listed_ids(superadmin_client, graph_id=graph_id, created_at_after=first, created_at_before=third) == set(
        session_dataset.mixed_ids
    )


def test_id_search_matches_a_part_of_the_id(superadmin_client: ApiClient, session_dataset: SessionDataset) -> None:
    graph_id = session_dataset.mixed_flow.graph_id
    searched = str(session_dataset.failed_id)

    rows = list_sessions(superadmin_client, graph_id=graph_id, id_search=searched)

    assert session_dataset.failed_id in {row["id"] for row in rows}
    assert all(searched in str(row["id"]) for row in rows)
    assert list_sessions(superadmin_client, graph_id=graph_id, id_search="not-a-number") == []


def test_list_is_paged_and_newest_first(superadmin_client: ApiClient, session_dataset: SessionDataset) -> None:
    body = superadmin_client.get(
        "/api/sessions/",
        params={"detailed": "false", "graph_id": session_dataset.mixed_flow.graph_id, "limit": 2},
    ).json()

    assert body["count"] == 3
    assert [row["id"] for row in body["results"]] == [session_dataset.failed_id, session_dataset.second_ended_id]


def test_light_rows_name_the_flow_and_the_trigger(
    superadmin_client: ApiClient, session_dataset: SessionDataset
) -> None:
    [row] = list_sessions(superadmin_client, graph_id=session_dataset.telegram_flow.graph_id)

    assert row["graph_name"] == session_dataset.telegram_flow.created["name"]
    assert row["trigger"]["trigger_type"] == "telegram"
    assert row["trigger"]["is_test_run"] is True


@pytest.mark.xfail(
    strict=True,
    reason="Product bug: /api/sessions/statuses/ applies the list's default ordering (-created_at, id) before "
    "values().annotate(), so rows are grouped per session and a flow's count per status never exceeds 1",
)
def test_status_counts_per_flow(superadmin_client: ApiClient, session_dataset: SessionDataset) -> None:
    counts = superadmin_client.get(
        "/api/sessions/statuses/", params={"graph_id": session_dataset.mixed_flow.graph_id}
    ).json()

    assert counts == {str(session_dataset.mixed_flow.graph_id): {"end": 2, "error": 1}}


# --- delete ------------------------------------------------------------------------------


@pytest.fixture
def disposable_flow(user_client: ApiClient) -> CreatedFlow:
    return create_flow(user_client, f"e2e-session-delete-{unique_suffix()}", start_end_flow_save_payload)


def finished_sessions(client: ApiClient, flow: CreatedFlow, count: int) -> list[int]:
    runs = [run_flow_and_wait(client, flow.graph_id, SUCCESS_INPUTS, RUN_TIMEOUT_SECONDS) for _ in range(count)]
    return [run.session_id for run in runs]


def test_single_delete_removes_one_session(user_client: ApiClient, disposable_flow: CreatedFlow) -> None:
    deleted_id, kept_id = finished_sessions(user_client, disposable_flow, 2)

    user_client.delete(f"/api/sessions/{deleted_id}/", expect=204)

    user_client.get(f"/api/sessions/{deleted_id}/", expect=404)
    assert listed_ids(user_client, graph_id=disposable_flow.graph_id) == {kept_id}


def test_bulk_delete_removes_the_selected_sessions(user_client: ApiClient, disposable_flow: CreatedFlow) -> None:
    first_id, second_id, kept_id = finished_sessions(user_client, disposable_flow, 3)

    body = user_client.post("/api/sessions/bulk_delete/", json={"ids": [first_id, second_id]}, expect=200).json()

    assert body == {"deleted": 2, "ids": [first_id, second_id]}
    user_client.get(f"/api/sessions/{first_id}/", expect=404)
    user_client.get(f"/api/sessions/{second_id}/", expect=404)
    assert listed_ids(user_client, graph_id=disposable_flow.graph_id) == {kept_id}


def test_bulk_delete_leaves_another_orgs_session_alone(
    user_client: ApiClient,
    other_org_superadmin_client: ApiClient,
    other_org_graph: dict,
    disposable_flow: CreatedFlow,
) -> None:
    [own_id] = finished_sessions(user_client, disposable_flow, 1)
    foreign_id = start_session(other_org_superadmin_client, other_org_graph["id"], {})["session_id"]

    body = user_client.post("/api/sessions/bulk_delete/", json={"ids": [own_id, foreign_id]}, expect=200).json()

    # Only the caller's own session is deleted; `ids` just echoes the request.
    assert body["deleted"] == 1
    user_client.get(f"/api/sessions/{own_id}/", expect=404)
    other_org_superadmin_client.get(f"/api/sessions/{foreign_id}/", expect=200)


@pytest.mark.parametrize("body", [{}, {"ids": []}, {"ids": ["1"]}, {"ids": [0]}])
def test_bulk_delete_refuses_a_bad_body(user_client: ApiClient, body: dict) -> None:
    response = user_client.post("/api/sessions/bulk_delete/", json=body, expect=400)

    assert "ids" in response.json()["detail"]


def test_reader_may_read_but_not_delete(
    reader_client: ApiClient, user_client: ApiClient, disposable_flow: CreatedFlow
) -> None:
    [session_id] = finished_sessions(user_client, disposable_flow, 1)

    reader_client.get(f"/api/sessions/{session_id}/")
    assert_error(
        reader_client.post("/api/sessions/bulk_delete/", json={"ids": [session_id]}, expect=None),
        403,
        "permission_denied",
    )
    assert_error(reader_client.delete(f"/api/sessions/{session_id}/", expect=None), 403, "permission_denied")
    user_client.get(f"/api/sessions/{session_id}/")
