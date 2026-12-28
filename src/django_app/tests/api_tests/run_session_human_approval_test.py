"""Running a flow with a Human approval node: what crew receives, when the run is refused
(no active approvers, inside an inline subflow), and that a resume is not.
"""

import json

import pytest

from rbac.models import OrganizationUser
from tables.models import Session, SubGraphNode
from tests.error_envelope import details_by_attr
from tests.human_approval_helpers import (
    MESSAGE,
    OPTIONS,
    TEXT_FORM,
    add_human_node,
    api_key_client,
    choices_form,
    connect,
    decide,
    flow_with_start,
    org_client,
    published_session_payloads,
    python_node,
    request_id_of,
    waiting_session,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

INLINE_REFUSAL = "A Human approval node cannot run inside an inline subflow."


@pytest.fixture
def editor(admin_acme, acme):
    return org_client(admin_acme, acme)


@pytest.fixture
def run(django_capture_on_commit_callbacks):
    """Start `graph` over the API; crew hears of it once the request's transaction commits."""

    def start(client, graph):
        with django_capture_on_commit_callbacks(execute=True):
            return client.post(
                "/api/run-session/", {"graph_id": graph.id, "variables": {}}, format="json"
            )

    return start


@pytest.mark.django_db
def test_inline_subflow_with_a_human_node_errors_the_session_and_publishes_nothing(
    editor, run, acme, admin_acme, redis_client_mock
):
    child, child_start = flow_with_start(acme, "Approval child")
    human_node = add_human_node(editor, child, approver_user_ids=[admin_acme.id])
    connect(child, child_start.id, human_node["id"])
    parent, parent_start = flow_with_start(acme, "Parent")
    # Written past the save guard, as a row from before it existed would be.
    subflow_node = SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="Run child", node_number=1, separate_session=False
    )
    connect(parent, parent_start.id, subflow_node.id)

    run(editor, parent)

    session = Session.objects.get(graph=parent)
    assert session.status == Session.SessionStatus.ERROR
    assert INLINE_REFUSAL in session.status_data["reason"]
    assert published_session_payloads(redis_client_mock) == []


@pytest.mark.django_db
def test_crew_receives_the_node_with_runtime_route_names_and_no_approvers(
    editor, run, acme, admin_acme, redis_client_mock, org_storage
):
    org_storage(acme)
    graph, start = flow_with_start(acme, "Refunds")
    pay_out = python_node(graph, "Pay out", 2)
    tell_customer = python_node(graph, "Tell the customer", 3)
    human_node = add_human_node(
        editor,
        graph,
        approver_user_ids=[admin_acme.id],
        approved_next_node_id=pay_out.id,
        rejected_next_node_id=tell_customer.id,
    )
    connect(graph, start.id, human_node["id"])

    response = run(editor, graph)

    assert response.status_code == 201, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    (crew_node,) = payload["graph"]["human_approval_node_list"]
    # Crew sends it back as the pause's node_id.
    assert crew_node["id"] == human_node["id"]
    assert crew_node["message"] == MESSAGE
    assert crew_node["output_variable_path"] == "variables.approval"
    assert crew_node["approved_next_node"] == f"Pay out #2 #{pay_out.id}"
    assert crew_node["rejected_next_node"] == f"Tell the customer #3 #{tell_customer.id}"
    assert crew_node["timeout_next_node"] is None
    assert "approver_user_ids" not in crew_node
    assert admin_acme.email not in json.dumps(payload)


def _remove_from_org(approver, acme):
    OrganizationUser.objects.filter(user=approver, org=acme).delete()


def _deactivate(approver, acme):
    approver.is_active = False
    approver.save(update_fields=["is_active"])


def _run_refusal(client, graph) -> str | None:
    response = client.get(f"/api/graphs/{graph.id}/run-check/")
    assert response.status_code == 200, response.content
    return response.data["run_refusal"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("with_approver", "after_save"),
    [
        pytest.param(False, None, id="no-approvers"),
        pytest.param(True, _remove_from_org, id="only-approver-left-the-org"),
        pytest.param(True, _deactivate, id="only-approver-deactivated"),
    ],
)
def test_a_run_with_a_human_node_without_active_approvers_is_refused(
    editor, run, acme, admin_acme, member_only, redis_client_mock, with_approver, after_save
):
    graph, start = flow_with_start(acme, "Refunds")
    human_node = add_human_node(
        editor, graph, approver_user_ids=[member_only.id] if with_approver else []
    )
    # An active approver of another node does not stand in for the missing one.
    add_human_node(
        editor, graph, node_name="Final approval", approver_user_ids=[admin_acme.id]
    )
    connect(graph, start.id, human_node["id"])
    if after_save is not None:
        after_save(member_only, acme)
    refusal = (
        f'Human approval node "Refund approval #{human_node["node_number"]}" '
        "has no active approvers."
    )

    response = run(editor, graph)

    assert response.status_code == 400, response.content
    assert details_by_attr(response.json()) == {None: [refusal]}
    session = Session.objects.get(graph=graph)
    assert session.status == Session.SessionStatus.ERROR
    assert refusal in session.status_data["reason"]
    assert published_session_payloads(redis_client_mock) == []
    assert _run_refusal(editor, graph) == refusal


@pytest.mark.django_db
@pytest.mark.parametrize(
    "deactivate_or_remove",
    [
        pytest.param(_remove_from_org, id="other-approver-left-the-org"),
        pytest.param(_deactivate, id="other-approver-deactivated"),
    ],
)
def test_one_active_approver_is_enough_to_run(
    editor, run, acme, admin_acme, member_only, redis_client_mock, deactivate_or_remove
):
    graph, start = flow_with_start(acme, "Refunds")
    human_node = add_human_node(
        editor, graph, approver_user_ids=[admin_acme.id, member_only.id]
    )
    connect(graph, start.id, human_node["id"])
    deactivate_or_remove(member_only, acme)

    assert _run_refusal(editor, graph) is None
    response = run(editor, graph)

    assert response.status_code == 201, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    (crew_node,) = payload["graph"]["human_approval_node_list"]
    assert crew_node["has_approvers"] is True


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("leaver_approves", "expected_has_approvers"),
    [
        pytest.param(
            "Refund approval",
            {"Refund approval": False, "Final approval": True, "Child approval": True},
            id="of-the-paused-node",
        ),
        pytest.param(
            "Final approval",
            {"Refund approval": True, "Final approval": False, "Child approval": True},
            id="of-another-node",
        ),
        pytest.param(
            "Child approval",
            {"Refund approval": True, "Final approval": True, "Child approval": False},
            id="of-a-node-in-a-separate-session-subflow",
        ),
    ],
)
def test_a_paused_session_whose_approvers_left_is_still_resumed_with_its_decision(
    editor,
    acme,
    admin_acme,
    member_only,
    issue_api_key,
    redis_client_mock,
    django_capture_on_commit_callbacks,
    leaver_approves,
    expected_has_approvers,
):
    def approver_ids(node_name):
        return [member_only.id if node_name == leaver_approves else admin_acme.id]

    child, child_start = flow_with_start(acme, "Approval child")
    child_node = add_human_node(
        editor, child, node_name="Child approval", approver_user_ids=approver_ids("Child approval")
    )
    connect(child, child_start.id, child_node["id"])
    graph, start = flow_with_start(acme, "Refunds")
    SubGraphNode.objects.create(
        graph=graph, subgraph=child, node_name="Run child", node_number=9, separate_session=True
    )
    paused_node = add_human_node(
        editor, graph, approver_user_ids=approver_ids("Refund approval")
    )
    add_human_node(
        editor, graph, node_name="Final approval", approver_user_ids=approver_ids("Final approval")
    )
    connect(graph, start.id, paused_node["id"])
    raw_key, _ = issue_api_key(user=None, name="crew")
    session = waiting_session(api_key_client(raw_key), graph, paused_node)
    decider = org_client(
        member_only if leaver_approves == "Refund approval" else admin_acme, acme
    )
    request_id = request_id_of(decider, session)
    redis_client_mock.publish.reset_mock()

    # The approver leaves after the decision is stored and before the resume is published.
    with django_capture_on_commit_callbacks() as resume_callbacks:
        assert decide(decider, request_id, "approved").status_code == 200
    _remove_from_org(member_only, acme)
    for callback in resume_callbacks:
        callback()

    (payload,) = published_session_payloads(redis_client_mock)
    assert payload["id"] == session.id
    assert payload["resume"]["decision"]["decision"] == "approved"
    (child_payload,) = payload["unique_subgraph_list"]
    assert {
        node["node_name"].split(" #")[0]: node["has_approvers"]
        for flow in (payload["graph"], child_payload["data"])
        for node in flow["human_approval_node_list"]
    } == expected_has_approvers
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("form", "expected_form"),
    [
        pytest.param(
            choices_form(allow_multiple=True, allow_other=True),
            {
                "response_type": "choices",
                "choices": OPTIONS,
                "allow_multiple_choices": True,
                "allow_other_answer": True,
            },
            id="choices",
        ),
        pytest.param(
            TEXT_FORM,
            {
                "response_type": "text",
                "choices": [],
                "allow_multiple_choices": False,
                "allow_other_answer": False,
            },
            id="text",
        ),
    ],
)
def test_crew_receives_the_form_and_the_answered_route_by_runtime_name(
    editor, run, acme, admin_acme, redis_client_mock, org_storage, form, expected_form
):
    org_storage(acme)
    graph, start = flow_with_start(acme, "Refunds")
    pay_out = python_node(graph, "Pay out", 2)
    human_node = add_human_node(
        editor,
        graph,
        approver_user_ids=[admin_acme.id],
        answered_next_node_id=pay_out.id,
        **form,
    )
    connect(graph, start.id, human_node["id"])

    response = run(editor, graph)

    assert response.status_code == 201, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    (crew_node,) = payload["graph"]["human_approval_node_list"]
    assert {
        field: crew_node[field]
        for field in (
            "response_type",
            "choices",
            "allow_multiple_choices",
            "allow_other_answer",
            "answered_next_node",
            "approved_next_node",
            "rejected_next_node",
        )
    } == {
        **expected_form,
        "answered_next_node": f"Pay out #2 #{pay_out.id}",
        "approved_next_node": None,
        "rejected_next_node": None,
    }
